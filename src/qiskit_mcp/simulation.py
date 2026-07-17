"""Local execution: Aer sampling, exact statevectors, and transpilation stats."""

from __future__ import annotations

import cmath
import math

from qiskit import QuantumCircuit, transpile
from qiskit.quantum_info import Statevector
from qiskit_aer import AerSimulator

from .circuits import CircuitSpecError

MAX_SHOTS = 100_000
MAX_STATEVECTOR_QUBITS = 20
AMPLITUDE_THRESHOLD = 1e-10

# IBM's standard basis, used when no concrete backend is targeted.
DEFAULT_BASIS_GATES = ["rz", "sx", "x", "cx", "id"]

_simulator = AerSimulator()


def _has_measurements(circuit: QuantumCircuit) -> bool:
    return any(instruction.operation.name == "measure" for instruction in circuit.data)


def run_counts(circuit: QuantumCircuit, shots: int) -> dict:
    """Sample a circuit on Aer and return counts plus summary statistics."""
    if not isinstance(shots, int) or shots < 1:
        raise CircuitSpecError(f"shots must be a positive integer, got {shots!r}")
    if shots > MAX_SHOTS:
        raise CircuitSpecError(f"shots is capped at {MAX_SHOTS} for this server, got {shots}")

    auto_measured = False
    if not _has_measurements(circuit):
        circuit = circuit.copy()
        circuit.measure_all()
        auto_measured = True

    compiled = transpile(circuit, _simulator)
    counts = _simulator.run(compiled, shots=shots).result().get_counts()

    probabilities = {outcome: count / shots for outcome, count in counts.items()}
    entropy = -sum(p * math.log2(p) for p in probabilities.values() if p > 0)
    most_probable = max(counts, key=counts.get)

    return {
        "shots": shots,
        "auto_measured": auto_measured,
        "counts": dict(counts),
        "probabilities": {k: round(v, 6) for k, v in probabilities.items()},
        "most_probable_outcome": most_probable,
        "num_distinct_outcomes": len(counts),
        "shannon_entropy_bits": round(entropy, 6),
        "note": "Bitstrings are little-endian per Qiskit convention: the rightmost bit is qubit 0.",
    }


def get_statevector(circuit: QuantumCircuit) -> dict:
    """Exact statevector of a measurement-free circuit."""
    if circuit.num_qubits > MAX_STATEVECTOR_QUBITS:
        raise CircuitSpecError(
            f"Statevector simulation is capped at {MAX_STATEVECTOR_QUBITS} qubits (memory grows as 2^n); circuit has {circuit.num_qubits}"
        )
    if _has_measurements(circuit):
        raise CircuitSpecError(
            "This circuit contains measurements, so it has no single statevector. Remove the measure operations, or use run_simulation to sample it instead."
        )

    state = Statevector(circuit)

    amplitudes = {}
    for index, amplitude in enumerate(state.data):
        magnitude = abs(amplitude)
        if magnitude < AMPLITUDE_THRESHOLD:
            continue
        label = format(index, f"0{circuit.num_qubits}b")
        amplitudes[label] = {
            "real": round(amplitude.real, 8),
            "imag": round(amplitude.imag, 8),
            "magnitude": round(magnitude, 8),
            "phase_rad": round(cmath.phase(amplitude), 8),
            "probability": round(magnitude**2, 8),
        }

    return {
        "num_qubits": circuit.num_qubits,
        "nonzero_amplitudes": amplitudes,
        "num_nonzero": len(amplitudes),
        "note": "Basis labels are little-endian per Qiskit convention: the rightmost bit is qubit 0. Amplitudes below 1e-10 are omitted.",
    }


def transpile_stats(circuit: QuantumCircuit, backend=None, optimization_level: int = 1) -> dict:
    """Transpile a circuit and report depth/gate counts before and after.

    With no backend, targets IBM's generic basis gates.
    """
    if optimization_level not in (0, 1, 2, 3):
        raise CircuitSpecError(f"optimization_level must be 0-3, got {optimization_level!r}")

    def stats(qc: QuantumCircuit) -> dict:
        return {
            "depth": qc.depth(),
            "total_gates": sum(qc.count_ops().values()),
            "gate_counts": {name: int(count) for name, count in qc.count_ops().items()},
        }

    if backend is None:
        transpiled = transpile(circuit, basis_gates=DEFAULT_BASIS_GATES, optimization_level=optimization_level)
        target = f"generic basis {DEFAULT_BASIS_GATES}"
    else:
        transpiled = transpile(circuit, backend=backend, optimization_level=optimization_level)
        target = backend.name

    return {
        "target": target,
        "optimization_level": optimization_level,
        "before": stats(circuit),
        "after": stats(transpiled),
        "transpiled_qasm": _safe_qasm(transpiled),
    }


def _safe_qasm(circuit: QuantumCircuit) -> str | None:
    """Backend-transpiled circuits can contain constructs QASM 2 can't express."""
    from qiskit import qasm2

    try:
        return qasm2.dumps(circuit)
    except Exception:
        return None
