"""Optional IBM Quantum hardware path, gated on the IBM_QUANTUM_TOKEN env var.

qiskit-ibm-runtime is an optional dependency (install extra: [ibm]) and is
imported lazily so the simulator-only install never touches it.
"""

from __future__ import annotations

import os

TOKEN_ENV = "IBM_QUANTUM_TOKEN"

NO_TOKEN_MESSAGE = (
    f"No {TOKEN_ENV} environment variable is set, so real-hardware features are disabled. "
    "Local simulation via Aer works without it. To enable hardware access: "
    "(1) create a free IBM account at https://quantum.cloud.ibm.com (Open Plan — no credit card, "
    "includes roughly 10 minutes of real QPU time per month), "
    "(2) copy your API key from the dashboard, "
    f"(3) set it as {TOKEN_ENV} in this MCP server's environment (e.g. in the 'env' block of your "
    "Claude Desktop config) and restart the server. "
    "Also install the optional dependency: pip install 'qiskit-mcp-server[ibm]'."
)

NOT_INSTALLED_MESSAGE = (
    "qiskit-ibm-runtime is not installed. Install the optional extra to enable hardware access: "
    "pip install 'qiskit-mcp-server[ibm]'"
)


def get_service():
    """Return (service, None) when hardware access is available, else (None, reason)."""
    token = os.environ.get(TOKEN_ENV)
    if not token:
        return None, NO_TOKEN_MESSAGE
    try:
        from qiskit_ibm_runtime import QiskitRuntimeService
    except ImportError:
        return None, NOT_INSTALLED_MESSAGE
    try:
        service = QiskitRuntimeService(channel="ibm_quantum_platform", token=token)
    except Exception as exc:
        return None, f"Could not connect to IBM Quantum Platform: {exc}"
    return service, None


def list_hardware_backends(service) -> list[dict]:
    backends = []
    for backend in service.backends():
        try:
            status = backend.status()
            backends.append(
                {
                    "name": backend.name,
                    "type": "hardware" if not backend.simulator else "cloud_simulator",
                    "num_qubits": backend.num_qubits,
                    "operational": bool(status.operational),
                    "pending_jobs": int(status.pending_jobs),
                }
            )
        except Exception as exc:
            backends.append({"name": getattr(backend, "name", "unknown"), "error": str(exc)})
    return backends


def submit_circuit(service, circuit, backend_name: str | None, shots: int) -> dict:
    from qiskit import transpile
    from qiskit_ibm_runtime import SamplerV2

    if backend_name:
        backend = service.backend(backend_name)
    else:
        backend = service.least_busy(operational=True, simulator=False)

    if not any(instruction.operation.name == "measure" for instruction in circuit.data):
        circuit = circuit.copy()
        circuit.measure_all()

    # Hardware requires ISA circuits: transpiled to the backend's native gates and coupling.
    isa_circuit = transpile(circuit, backend=backend, optimization_level=1)
    job = SamplerV2(mode=backend).run([isa_circuit], shots=shots)

    return {
        "job_id": job.job_id(),
        "backend": backend.name,
        "shots": shots,
        "note": "Real-hardware jobs queue behind other users; use check_job_status with this job_id. "
        "Job IDs are stored by IBM and survive restarts of this server.",
    }


def job_status(service, job_id: str) -> dict:
    job = service.job(job_id)
    status = job.status()
    status_name = status if isinstance(status, str) else getattr(status, "name", str(status))

    response: dict = {"job_id": job_id, "status": status_name}
    if status_name.upper() == "DONE":
        result = job.result()
        pub_result = result[0]
        counts = None
        try:
            data = pub_result.data
            for field in ("meas", "c"):
                if hasattr(data, field):
                    counts = dict(getattr(data, field).get_counts())
                    break
            if counts is None:
                # Fall back to the first bit-array field present.
                values = list(data.values()) if hasattr(data, "values") else []
                if values:
                    counts = dict(values[0].get_counts())
        except Exception as exc:
            response["result_note"] = f"Job finished but counts could not be extracted: {exc}"
        if counts is not None:
            response["counts"] = counts
    elif status_name.upper() in {"ERROR", "CANCELLED", "FAILED"}:
        response["error_message"] = getattr(job, "error_message", lambda: None)() or "no details available"
    return response
