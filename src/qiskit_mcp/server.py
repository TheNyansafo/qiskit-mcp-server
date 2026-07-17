"""MCP server entry point.

Runs over stdio, so stdout belongs to the MCP protocol: all logging and
warnings are routed to stderr before anything else is imported.
"""

from __future__ import annotations

import logging
import sys
import warnings

logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
warnings.filterwarnings("ignore")

from mcp.server.fastmcp import FastMCP

from . import ibm
from .circuits import (
    MAX_QUBITS,
    SUPPORTED_GATES,
    CircuitSpecError,
    build_from_spec,
    describe_circuit,
    resolve_circuit,
    save_circuit,
)
from .simulation import MAX_SHOTS, MAX_STATEVECTOR_QUBITS, get_statevector as statevector_of, run_counts, transpile_stats

mcp = FastMCP("qiskit")

SPEC_HELP = (
    "Circuit inputs: pass ONE of circuit_id (from build_circuit), qasm (OpenQASM 2 string), "
    "or num_qubits + operations (inline spec, same format as build_circuit)."
)


def _error(exc: Exception) -> dict:
    return {"error": str(exc)}


@mcp.tool()
def build_circuit(num_qubits: int, operations: list[dict]) -> dict:
    """Build a quantum circuit from a simple gate list and store it for later tools.

    Each operation is an object like {"gate": "h", "qubits": [0]} or
    {"gate": "rx", "qubits": [0], "params": [1.5708]} or
    {"gate": "cx", "qubits": [0, 1]}. Supported gates: h, x, y, z, s, sdg, t,
    tdg, rx, ry, rz, p, cx, cz, swap, ccx, plus "measure" (optional "clbits")
    and "barrier". Qubits are 0-indexed; circuits are capped at 25 qubits.

    Returns a circuit_id (valid until this server restarts), the OpenQASM 2
    string (portable — any tool accepts it via the qasm parameter), and an
    ASCII diagram.
    """
    try:
        circuit = build_from_spec(num_qubits, operations)
    except CircuitSpecError as exc:
        return _error(exc)
    return {"circuit_id": save_circuit(circuit), **describe_circuit(circuit)}


@mcp.tool()
def run_simulation(
    circuit_id: str | None = None,
    qasm: str | None = None,
    num_qubits: int | None = None,
    operations: list[dict] | None = None,
    shots: int = 1024,
) -> dict:
    """Run a circuit on the local Aer simulator and return measurement counts.

    If the circuit has no measurements, all qubits are measured automatically.
    Returns counts, probabilities, the most probable outcome, and the Shannon
    entropy of the distribution. Shots are capped at 100,000.

    Circuit input: pass ONE of circuit_id, qasm, or num_qubits + operations.
    """
    try:
        circuit = resolve_circuit(circuit_id, qasm, num_qubits, operations)
        return run_counts(circuit, shots)
    except CircuitSpecError as exc:
        return _error(exc)
    except Exception as exc:
        return _error(RuntimeError(f"Simulation failed: {exc}"))


@mcp.tool()
def get_statevector(
    circuit_id: str | None = None,
    qasm: str | None = None,
    num_qubits: int | None = None,
    operations: list[dict] | None = None,
) -> dict:
    """Compute the exact statevector of a measurement-free circuit.

    Returns nonzero amplitudes keyed by basis state (little-endian: rightmost
    bit is qubit 0), each with real/imag parts, magnitude, phase, and
    probability. Capped at 20 qubits. Circuits containing measurements are
    rejected — sample those with run_simulation instead.

    Circuit input: pass ONE of circuit_id, qasm, or num_qubits + operations.
    """
    try:
        circuit = resolve_circuit(circuit_id, qasm, num_qubits, operations)
        return statevector_of(circuit)
    except CircuitSpecError as exc:
        return _error(exc)
    except Exception as exc:
        return _error(RuntimeError(f"Statevector computation failed: {exc}"))


@mcp.tool()
def list_backends() -> dict:
    """List available backends: the local Aer simulator always, plus real IBM
    Quantum devices when an IBM_QUANTUM_TOKEN is configured."""
    result: dict = {
        "simulators": [
            {
                "name": "aer_simulator",
                "type": "local_simulator",
                "max_qubits_this_server": MAX_QUBITS,
                "description": "Qiskit Aer, runs locally, no account needed. Used by run_simulation.",
            },
            {
                "name": "statevector (exact)",
                "type": "local_exact",
                "max_qubits_this_server": MAX_STATEVECTOR_QUBITS,
                "description": "Exact statevector via qiskit.quantum_info. Used by get_statevector.",
            },
        ]
    }
    service, reason = ibm.get_service()
    if service is None:
        result["ibm_hardware"] = []
        result["ibm_hardware_status"] = reason
    else:
        try:
            result["ibm_hardware"] = ibm.list_hardware_backends(service)
        except Exception as exc:
            result["ibm_hardware_status"] = f"Connected, but listing backends failed: {exc}"
    return result


@mcp.tool()
def transpile_circuit(
    circuit_id: str | None = None,
    qasm: str | None = None,
    num_qubits: int | None = None,
    operations: list[dict] | None = None,
    backend_name: str | None = None,
    optimization_level: int = 1,
) -> dict:
    """Transpile a circuit and report depth and gate counts before and after.

    With no backend_name, targets IBM's generic basis gates (rz, sx, x, cx, id).
    Naming a real backend requires an IBM_QUANTUM_TOKEN. optimization_level is
    0-3 (default 1; higher tries harder to shrink the circuit).

    Circuit input: pass ONE of circuit_id, qasm, or num_qubits + operations.
    """
    try:
        circuit = resolve_circuit(circuit_id, qasm, num_qubits, operations)
        backend = None
        if backend_name:
            service, reason = ibm.get_service()
            if service is None:
                return _error(RuntimeError(f"Transpiling for real backend '{backend_name}' needs IBM access. {reason}"))
            backend = service.backend(backend_name)
        return transpile_stats(circuit, backend=backend, optimization_level=optimization_level)
    except CircuitSpecError as exc:
        return _error(exc)
    except Exception as exc:
        return _error(RuntimeError(f"Transpilation failed: {exc}"))


@mcp.tool()
def submit_to_hardware(
    circuit_id: str | None = None,
    qasm: str | None = None,
    num_qubits: int | None = None,
    operations: list[dict] | None = None,
    backend_name: str | None = None,
    shots: int = 1024,
) -> dict:
    """Submit a circuit to a real IBM Quantum device (requires IBM_QUANTUM_TOKEN).

    Uses the named backend, or the least-busy operational device if none is
    given. The circuit is transpiled to the device automatically, and measured
    on all qubits if it has no measurements. Returns a job_id for
    check_job_status. Note: this consumes your monthly free QPU allowance.

    Circuit input: pass ONE of circuit_id, qasm, or num_qubits + operations.
    """
    service, reason = ibm.get_service()
    if service is None:
        return _error(RuntimeError(reason))
    if not isinstance(shots, int) or not 1 <= shots <= MAX_SHOTS:
        return _error(CircuitSpecError(f"shots must be between 1 and {MAX_SHOTS}, got {shots!r}"))
    try:
        circuit = resolve_circuit(circuit_id, qasm, num_qubits, operations)
        return ibm.submit_circuit(service, circuit, backend_name, shots)
    except CircuitSpecError as exc:
        return _error(exc)
    except Exception as exc:
        return _error(RuntimeError(f"Hardware submission failed: {exc}"))


@mcp.tool()
def check_job_status(job_id: str) -> dict:
    """Check an IBM Quantum job (requires IBM_QUANTUM_TOKEN). Returns the job
    status, and measurement counts once the job is done. Works across server
    restarts — jobs are stored on IBM's side."""
    service, reason = ibm.get_service()
    if service is None:
        return _error(RuntimeError(reason))
    try:
        return ibm.job_status(service, job_id)
    except Exception as exc:
        return _error(RuntimeError(f"Could not fetch job '{job_id}': {exc}"))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
