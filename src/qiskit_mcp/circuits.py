"""Circuit spec validation, construction, and the in-memory circuit store.

Circuits are identified by short hex IDs. The store lives in process memory
and resets when the server restarts — callers who need portability should
hold on to the QASM string returned by build_circuit instead.
"""

from __future__ import annotations

import math
import uuid

from qiskit import QuantumCircuit, qasm2

MAX_QUBITS = 25

# gate name -> (number of qubits, number of float params)
SUPPORTED_GATES: dict[str, tuple[int, int]] = {
    "h": (1, 0),
    "x": (1, 0),
    "y": (1, 0),
    "z": (1, 0),
    "s": (1, 0),
    "sdg": (1, 0),
    "t": (1, 0),
    "tdg": (1, 0),
    "rx": (1, 1),
    "ry": (1, 1),
    "rz": (1, 1),
    "p": (1, 1),
    "cx": (2, 0),
    "cz": (2, 0),
    "swap": (2, 0),
    "ccx": (3, 0),
}


class CircuitSpecError(ValueError):
    """A circuit spec failed validation. The message is safe to show the caller."""


_store: dict[str, QuantumCircuit] = {}


def save_circuit(circuit: QuantumCircuit) -> str:
    circuit_id = uuid.uuid4().hex[:8]
    _store[circuit_id] = circuit
    return circuit_id


def _validate_qubits(qubits: object, expected: int, gate: str, num_qubits: int) -> list[int]:
    if not isinstance(qubits, list) or not all(isinstance(q, int) for q in qubits):
        raise CircuitSpecError(f"'qubits' for gate '{gate}' must be a list of integers, got {qubits!r}")
    if len(qubits) != expected:
        raise CircuitSpecError(f"Gate '{gate}' takes {expected} qubit(s), got {len(qubits)}: {qubits}")
    if len(set(qubits)) != len(qubits):
        raise CircuitSpecError(f"Gate '{gate}' was given duplicate qubits: {qubits}")
    for q in qubits:
        if not 0 <= q < num_qubits:
            raise CircuitSpecError(
                f"Qubit index {q} for gate '{gate}' is out of range (circuit has {num_qubits} qubits, valid indices 0-{num_qubits - 1})"
            )
    return qubits


def build_from_spec(num_qubits: int, operations: list[dict]) -> QuantumCircuit:
    """Build a QuantumCircuit from a simple JSON-friendly spec.

    Each operation is {"gate": name, "qubits": [...], "params": [...]}.
    "measure" and "barrier" are also accepted as gate names. A classical
    register is only added when the spec contains measure operations, so
    that run_simulation's auto-measurement produces clean count keys.
    """
    if not isinstance(num_qubits, int) or num_qubits < 1:
        raise CircuitSpecError(f"num_qubits must be a positive integer, got {num_qubits!r}")
    if num_qubits > MAX_QUBITS:
        raise CircuitSpecError(f"num_qubits is capped at {MAX_QUBITS} for this server, got {num_qubits}")
    if not isinstance(operations, list):
        raise CircuitSpecError("operations must be a list of gate objects")

    has_measure = any(isinstance(op, dict) and op.get("gate") == "measure" for op in operations)
    circuit = QuantumCircuit(num_qubits, num_qubits) if has_measure else QuantumCircuit(num_qubits)

    for i, op in enumerate(operations):
        if not isinstance(op, dict) or "gate" not in op:
            raise CircuitSpecError(f"Operation {i} must be an object with a 'gate' key, got {op!r}")
        gate = op["gate"]

        if gate == "barrier":
            qubits = op.get("qubits")
            if qubits is None:
                circuit.barrier()
            else:
                circuit.barrier(_validate_qubits(qubits, len(qubits) if isinstance(qubits, list) and qubits else 1, "barrier", num_qubits))
            continue

        if gate == "measure":
            qubits = _validate_qubits(op.get("qubits", []), len(op.get("qubits", [])) or 1, "measure", num_qubits)
            clbits = op.get("clbits", qubits)
            if not isinstance(clbits, list) or len(clbits) != len(qubits):
                raise CircuitSpecError(f"'clbits' for measure must match the number of qubits ({len(qubits)}), got {clbits!r}")
            for c in clbits:
                if not isinstance(c, int) or not 0 <= c < num_qubits:
                    raise CircuitSpecError(f"Classical bit index {c} is out of range (0-{num_qubits - 1})")
            circuit.measure(qubits, clbits)
            continue

        if gate not in SUPPORTED_GATES:
            raise CircuitSpecError(
                f"Unknown gate '{gate}' (operation {i}). Supported gates: {', '.join(sorted(SUPPORTED_GATES))}, measure, barrier"
            )

        n_qubits, n_params = SUPPORTED_GATES[gate]
        qubits = _validate_qubits(op.get("qubits", []), n_qubits, gate, num_qubits)

        params = op.get("params", [])
        if not isinstance(params, list) or not all(isinstance(p, (int, float)) and math.isfinite(p) for p in params):
            raise CircuitSpecError(f"'params' for gate '{gate}' must be a list of finite numbers, got {params!r}")
        if len(params) != n_params:
            raise CircuitSpecError(f"Gate '{gate}' takes {n_params} parameter(s), got {len(params)}")

        getattr(circuit, gate)(*params, *qubits)

    return circuit


def resolve_circuit(
    circuit_id: str | None = None,
    qasm: str | None = None,
    num_qubits: int | None = None,
    operations: list[dict] | None = None,
) -> QuantumCircuit:
    """Turn whichever input the caller provided into a QuantumCircuit.

    Accepts exactly one of: a stored circuit_id, an OpenQASM 2 string, or an
    inline spec (num_qubits + operations).
    """
    sources = [circuit_id is not None, qasm is not None, operations is not None]
    if sum(sources) != 1:
        raise CircuitSpecError(
            "Provide exactly one circuit source: 'circuit_id' (from build_circuit), 'qasm' (OpenQASM 2 string), or 'num_qubits' + 'operations' (inline spec)"
        )

    if circuit_id is not None:
        circuit = _store.get(circuit_id)
        if circuit is None:
            known = ", ".join(_store) if _store else "none — the store resets when the server restarts"
            raise CircuitSpecError(f"No stored circuit with id '{circuit_id}'. Known ids: {known}")
        return circuit

    if qasm is not None:
        try:
            circuit = qasm2.loads(qasm)
        except Exception as exc:
            raise CircuitSpecError(f"Could not parse QASM: {exc}") from exc
        if circuit.num_qubits > MAX_QUBITS:
            raise CircuitSpecError(f"Circuit has {circuit.num_qubits} qubits; this server caps circuits at {MAX_QUBITS}")
        return circuit

    if num_qubits is None:
        raise CircuitSpecError("An inline spec needs 'num_qubits' alongside 'operations'")
    return build_from_spec(num_qubits, operations)


def describe_circuit(circuit: QuantumCircuit) -> dict:
    """QASM + text drawing + basic shape info for a circuit."""
    return {
        "num_qubits": circuit.num_qubits,
        "num_clbits": circuit.num_clbits,
        "depth": circuit.depth(),
        "gate_counts": {name: int(count) for name, count in circuit.count_ops().items()},
        "qasm": qasm2.dumps(circuit),
        "diagram": str(circuit.draw(output="text")),
    }
