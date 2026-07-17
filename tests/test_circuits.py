import pytest

from qiskit_mcp.circuits import (
    CircuitSpecError,
    build_from_spec,
    describe_circuit,
    resolve_circuit,
    save_circuit,
)

BELL_OPS = [{"gate": "h", "qubits": [0]}, {"gate": "cx", "qubits": [0, 1]}]


def test_build_bell_circuit():
    circuit = build_from_spec(2, BELL_OPS)
    assert circuit.num_qubits == 2
    assert circuit.num_clbits == 0  # no measure ops -> no classical register
    assert dict(circuit.count_ops()) == {"h": 1, "cx": 1}


def test_measure_op_adds_classical_register():
    circuit = build_from_spec(2, BELL_OPS + [{"gate": "measure", "qubits": [0, 1]}])
    assert circuit.num_clbits == 2
    assert circuit.count_ops()["measure"] == 2


def test_parameterized_gate():
    circuit = build_from_spec(1, [{"gate": "rx", "qubits": [0], "params": [3.14159]}])
    assert circuit.count_ops()["rx"] == 1


@pytest.mark.parametrize(
    "num_qubits,ops,match",
    [
        (2, [{"gate": "frobnicate", "qubits": [0]}], "Unknown gate"),
        (2, [{"gate": "h", "qubits": [5]}], "out of range"),
        (2, [{"gate": "cx", "qubits": [0]}], "takes 2 qubit"),
        (2, [{"gate": "cx", "qubits": [1, 1]}], "duplicate"),
        (1, [{"gate": "rx", "qubits": [0]}], "1 parameter"),
        (1, [{"gate": "rx", "qubits": [0], "params": ["a"]}], "finite numbers"),
        (0, [], "positive integer"),
        (99, [], "capped"),
        (2, "not-a-list", "must be a list"),
        (2, [{"qubits": [0]}], "'gate' key"),
    ],
)
def test_bad_specs_raise_useful_errors(num_qubits, ops, match):
    with pytest.raises(CircuitSpecError, match=match):
        build_from_spec(num_qubits, ops)


def test_store_roundtrip():
    circuit = build_from_spec(2, BELL_OPS)
    circuit_id = save_circuit(circuit)
    assert resolve_circuit(circuit_id=circuit_id) is circuit


def test_resolve_unknown_id():
    with pytest.raises(CircuitSpecError, match="No stored circuit"):
        resolve_circuit(circuit_id="does-not-exist")


def test_resolve_requires_exactly_one_source():
    with pytest.raises(CircuitSpecError, match="exactly one"):
        resolve_circuit()
    with pytest.raises(CircuitSpecError, match="exactly one"):
        resolve_circuit(circuit_id="abc", qasm="OPENQASM 2.0;")


def test_qasm_roundtrip():
    described = describe_circuit(build_from_spec(2, BELL_OPS))
    rebuilt = resolve_circuit(qasm=described["qasm"])
    assert dict(rebuilt.count_ops()) == {"h": 1, "cx": 1}


def test_bad_qasm_message():
    with pytest.raises(CircuitSpecError, match="Could not parse QASM"):
        resolve_circuit(qasm="this is not qasm")


def test_describe_contains_diagram_and_qasm():
    described = describe_circuit(build_from_spec(2, BELL_OPS))
    assert "OPENQASM 2.0" in described["qasm"]
    assert "H" in described["diagram"] or "h" in described["diagram"]
    assert described["depth"] == 2
