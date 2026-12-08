"""
services/docker-compose.yml : aucun journal gardé, aucune télémétrie (#32).

Sans options de journalisation, Docker garde les journaux de chaque conteneur
sans limite de taille ni de durée. DoctorFill n'en garde aucun.
"""

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

SERVICES_DIR = Path(__file__).resolve().parents[2]
COMPOSE = SERVICES_DIR / "docker-compose.yml"


@pytest.fixture(scope="module")
def services():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


def test_no_service_keeps_logs(services):
    for name, service in services.items():
        assert (service.get("logging") or {}).get("driver") == "none", name


def test_no_service_sends_usage_statistics(services):
    for name, service in services.items():
        env = service.get("environment") or {}
        assert env.get("DO_NOT_TRACK") == "1", name
        assert env.get("HF_HUB_DISABLE_TELEMETRY") == "1", name
    assert services["orchestrator"]["environment"]["ANONYMIZED_TELEMETRY"] == "False"
    assert services["vllm"]["environment"]["VLLM_NO_USAGE_STATS"] == "1"


def test_vllm_logs_no_request(services):
    command = services["vllm"]["command"]
    assert "--disable-uvicorn-access-log" in command
    assert "--enable-log-requests" not in command
    assert "--enable-log-outputs" not in command


@pytest.mark.parametrize("service", ["orchestrator", "marker_ocr", "tei"])
def test_uvicorn_runs_without_access_log(service):
    dockerfile = (SERVICES_DIR / service / "Dockerfile").read_text(encoding="utf-8")
    cmd = [line for line in dockerfile.splitlines() if line.startswith("CMD")]
    assert cmd and "--no-access-log" in cmd[-1]


def test_job_files_live_in_memory(services):
    assert any(t.startswith("/tmp/doctorfill_jobs") for t in services["orchestrator"]["tmpfs"])
    assert any(t.startswith("/tmp/pdf_uploads") for t in services["marker_ocr"]["tmpfs"])


def test_ocr_cache_expires_with_the_jobs(services):
    env = services["marker_ocr"].get("environment") or {}
    assert "OCR_CACHE_TTL_SECONDS" in env
    assert "JOB_RETENTION_SECONDS" in str(env["OCR_CACHE_TTL_SECONDS"])


def test_vllm_stays_offline_and_quiet(services):
    assert services["vllm"]["environment"]["HF_HUB_OFFLINE"] == "1"
    assert "--disable-log-stats" in services["vllm"]["command"]


def test_legacy_ocr_cache_purge_is_wired_and_off_by_default(services):
    value = str(services["marker_ocr"]["environment"]["PURGE_LEGACY_OCR_CACHE"])
    assert "PURGE_LEGACY_OCR_CACHE" in value and value.endswith(":-false}")


def test_no_service_dumps_its_memory(services):
    # Un core dump recopie la mémoire du processus, donc les dossiers, sur le disque.
    for name, service in services.items():
        assert (service.get("ulimits") or {}).get("core") == 0, name
