"""
/health: public liveness probe, build details only with the API key.

Without a key the endpoint must not reveal version, commit or model (it is
reachable from the Internet through the tunnel); container healthchecks only
need a 200. The frontend (through the Pages proxy) and the evaluation scripts
send the key and still get the details.
"""

import pytest
from fastapi.testclient import TestClient

import app as orchestrator

KEY = "test-key"
DETAIL_FIELDS = {"version", "build", "commit", "built_at", "model", "forms"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(orchestrator, "API_KEY", KEY)
    return TestClient(orchestrator.app)


def test_health_without_key_is_minimal(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# Non-ASCII bytes used to reach compare_digest as a str and raise a TypeError.
@pytest.mark.parametrize("supplied", [b"wrong", b"", "clé".encode("utf-8")])
def test_health_with_bad_key_is_minimal(client, supplied):
    resp = client.get("/health", headers={"X-API-Key": supplied})
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_health_with_key_has_details(client):
    resp = client.get("/health", headers={"X-API-Key": KEY})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert DETAIL_FIELDS <= body.keys()


def test_health_without_configured_key_has_details(monkeypatch):
    # Local development: no API_KEY means no authentication anywhere.
    monkeypatch.setattr(orchestrator, "API_KEY", "")
    body = TestClient(orchestrator.app).get("/health").json()
    assert DETAIL_FIELDS <= body.keys()


def test_other_routes_still_require_the_key(client):
    assert client.get("/forms").status_code == 403
    assert client.get("/forms", headers={"X-API-Key": "wrong"}).status_code == 403
    assert client.get("/forms", headers={"X-API-Key": KEY}).status_code == 200


# --- Démarrage sans clé, docs, routes retirées (revue 07.12, bloquant 5).

def test_refuses_to_start_without_api_key():
    import os
    import subprocess
    import sys
    from pathlib import Path
    env = {k: v for k, v in os.environ.items() if k not in ("API_KEY", "ALLOW_NO_API_KEY")}
    proc = subprocess.run([sys.executable, "-c", "import app"], cwd=Path(orchestrator.__file__).parent,
                          env=env, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "API_KEY" in proc.stderr


def test_docs_and_debug_route_are_gone(client):
    headers = {"X-API-Key": KEY}
    for path in ("/docs", "/redoc", "/openapi.json", "/debug/" + "a" * 32):
        assert client.get(path, headers=headers).status_code == 404, path
    # Sans clé, ces chemins ne contournent plus le contrôle.
    assert client.get("/openapi.json").status_code == 403


def test_enabled_docs_still_need_the_key(monkeypatch, client):
    monkeypatch.setattr(orchestrator, "_disable_docs", False)
    # Les routes de docs sont fixées à la création de l'app : seul le contrôle
    # de la clé est vérifié ici.
    assert client.get("/openapi.json").status_code == 403
