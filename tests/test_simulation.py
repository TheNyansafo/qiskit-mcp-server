import math

import pytest

from qiskit_mcp.circuits import CircuitSpecError, build_from_spec
from qiskit_mcp.simulation import get_statevector, run_counts, transpile_stats

BELL_OPS = [{"gate": "h", "qubits": [0]}, {"gate": "cx", "qubits": [0, 1]}]
GHZ_OPS = [
    {"gate": "h", "qubits": [0]},
    {"gate": "cx", "qubits": [0, 1]},
    {"gate": "cx", "qubits": [1, 2]},
]


def test_bell_counts_are_correlated_and_balanced():
    result = run_counts(build_from_spec(2, BELL_OPS), shots=4000)
    assert result["auto_measured"] is True
    assert set(result["counts"]) <= {"00", "11"}
    # ~50/50 within a generous tolerance
    assert 0.4 < result["probabilities"]["00"] < 0.6
    assert 0.9 < result["shannon_entropy_bits"] <= 1.0
    assert result["most_probable_outcome"] in {"00", "11"}


def test_explicit_measurement_not_auto_measured():
    circuit = build_from_spec(1, [{"gate": "x", "qubits": [0]}, {"gate": "measure", "qubits": [0]}])
    result = run_counts(circuit, shots=100)
    assert result["auto_measured"] is False
    assert result["counts"] == {"1": 100}
    assert result["shannon_entropy_bits"] == 0.0


def test_shot_limits():
    circuit = build_from_spec(1, [{"gate": "h", "qubits": [0]}])
    with pytest.raises(CircuitSpecError, match="capped"):
        run_counts(circuit, shots=1_000_001)
    with pytest.raises(CircuitSpecError, match="positive integer"):
        run_counts(circuit, shots=0)


def test_bell_statevector():
    result = get_statevector(build_from_spec(2, BELL_OPS))
    amps = result["nonzero_amplitudes"]
    assert set(amps) == {"00", "11"}
    for label in ("00", "11"):
        assert amps[label]["real"] == pytest.approx(1 / math.sqrt(2), abs=1e-6)
        assert amps[label]["imag"] == pytest.approx(0.0, abs=1e-6)
        assert amps[label]["probability"] == pytest.approx(0.5, abs=1e-6)


def test_ghz_statevector():
    result = get_statevector(build_from_spec(3, GHZ_OPS))
    assert set(result["nonzero_amplitudes"]) == {"000", "111"}


def test_statevector_rejects_measurements():
    circuit = build_from_spec(1, [{"gate": "h", "qubits": [0]}, {"gate": "measure", "qubits": [0]}])
    with pytest.raises(CircuitSpecError, match="measurements"):
        get_statevector(circuit)


def test_phase_shows_up_in_statevector():
    # H then Z on |0>: (|0> - |1>)/sqrt(2), so |1> has phase pi
    circuit = build_from_spec(1, [{"gate": "h", "qubits": [0]}, {"gate": "z", "qubits": [0]}])
    amps = get_statevector(circuit)["nonzero_amplitudes"]
    assert amps["1"]["phase_rad"] == pytest.approx(math.pi, abs=1e-6)


def test_transpile_to_generic_basis():
    result = transpile_stats(build_from_spec(2, BELL_OPS))
    assert result["before"]["gate_counts"] == {"h": 1, "cx": 1}
    # h is not a basis gate, so it must decompose into rz/sx
    after = set(result["after"]["gate_counts"])
    assert after <= {"rz", "sx", "x", "cx", "id"}
    assert result["after"]["depth"] >= result["before"]["depth"]
    assert "OPENQASM" in (result["transpiled_qasm"] or "")


def test_transpile_rejects_bad_level():
    with pytest.raises(CircuitSpecError, match="optimization_level"):
        transpile_stats(build_from_spec(2, BELL_OPS), optimization_level=7)
