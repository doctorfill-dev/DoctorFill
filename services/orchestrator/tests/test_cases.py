"""
Parcours « tri par date », par l'API HTTP, services simulés (marker, TEI, vLLM).

Ce qui est garanti :
- le parcours complet : dépôt, lecture des pièces, fiches, pré-sélection,
  choix du médecin, remplissage, /fields, /download, fiche de sélection ;
- la garantie centrale : après la sélection, le texte d'une pièce non retenue
  n'atteint plus le modèle — ni index, ni synthèse, ni extraction, ni chat,
  ni re-run, ni synthèse régénérée ;
- aucune autre destination réseau que les services configurés ;
- des journaux sans nom de fichier, texte, nom de patient ni date ;
- drapeau coupé : les routes n'existent pas (404).

Données fictives uniquement.
"""

from __future__ import annotations

import json
import logging
import re
import socket
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

import app as orchestrator
import prompts
from core import pieces as piece_cards
from tests import fakes
from tests.pdf_factory import make_acroform, read_fields

DEBUT = "01.03.2026"
MARKER = "ZZQ-ANTERIEUR-7731"           # n'existe que dans la pièce antérieure
UNTICKED = "ZZQ-DECOCHEE-4419"          # n'existe que dans une pièce pré-retenue, décochée par le médecin
PATIENT = "MOREL"

DOCS = {
    "01_consultation.pdf": (
        f"# Consultation\n\nLausanne, le 05.03.2026\n\nPatient : {PATIENT} Lucie, née le 02.02.1985.\n\n"
        "Lombalgie aiguë (M54.5) depuis le 01.03.2026. Incapacité de travail à 100 %."),
    "02_rapport_ancien.pdf": (
        f"# Rapport de neurochirurgie\n\nGenève, le 12.06.2019, dossier {MARKER}\n\nPatient : {PATIENT} Lucie.\n\n"
        f"Hernie discale L5-S1 opérée, dossier {MARKER}. Arrêt de travail du 03.06.2019 au 30.06.2019."),
    "03_note.pdf": f"# Note\n\nPatient : {PATIENT} Lucie.\n\nAppel de l'employeur au sujet de la reprise.",
    "04_urgences.pdf": (
        f"# Urgences\n\nLausanne, le 01.03.2026, réf. {UNTICKED}\n\nPatient : {PATIENT} Lucie.\n\n"
        "Blocage lombaire aigu, chute dans l'escalier."),
    "05_scan.pdf": None,                # l'OCR échoue
}

SYNTHESIS = {"patient": {"nom": PATIENT}, "diagnostics": [{"code_icd": "M54.5"}], "incapacites_travail": []}
ANSWERS = {"1.1": {"value": PATIENT, "source_quote": f"Patient : {PATIENT} Lucie"},
           "1.2": {"value": "M54.5", "source_quote": "Lombalgie aiguë (M54.5)"},
           "1.3": {"value": "01.03.2026", "source_quote": "depuis le 01.03.2026"}}

TEMPLATE = {
    "_reviewed": True,
    "fields": [
        {"comments": "Section 1"},
        {"id": "1.1", "name": "lastName", "question": "Nom du patient ?", "acroform_name": "lastName"},
        {"id": "1.2", "name": "diagnosis", "question": "Code du diagnostic ?", "acroform_name": "diagnosis"},
        {"id": "1.3", "name": "beginDate", "question": "Début de l'incapacité ? [format : JJ.MM.AAAA]",
         "type": "date", "acroform_name": "beginDate"},
    ],
}

# Ligne qui porte la date : « Genève, le 12.06.2019, dossier … ».
_CARD_DATE = re.compile(r"\b\w+, le (\d{2}\.\d{2}\.\d{4})[^\n]*")


class Services:
    """Marker, TEI et vLLM derrière un transport httpx ; chaque requête est gardée."""

    def __init__(self):
        self.requests: list[tuple[str, str]] = []     # (url, corps)
        self.fail_card_for: set[str] = set()
        self.system_prompts: list[str] = []
        self.texts_by_content: dict[bytes, str] = {}     # pièces hors DOCS, reconnues à leur contenu

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((str(request.url), request.content.decode("utf-8", "replace")))
        path = request.url.path
        if path.endswith("/extract"):
            name = fakes.uploaded_filename(request)
            text = DOCS[name] if name in DOCS else next(
                t for key, t in self.texts_by_content.items() if key in request.content)
            if text is None:
                return httpx.Response(500, json={"detail": "illisible"})
            return httpx.Response(200, json={"markdown": text})
        if path.endswith("/embed"):
            return fakes.embed_response(request)
        if path.endswith("/rerank"):
            return fakes.rerank_response(request)
        if not path.endswith("/chat/completions"):
            return httpx.Response(404)
        body = json.loads(request.content)
        self.system_prompts.append(body["messages"][0]["content"])
        if body.get("stream"):
            chunk = {"choices": [{"delta": {"content": "Réponse."}}]}
            return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        if fakes.is_piece_card(request):
            name = fakes.piece_card_filename(request)
            if name in self.fail_card_for:
                return httpx.Response(500, text="panne")
            content = body["messages"][1]["content"]
            found = _CARD_DATE.search(content)
            # Le marqueur d'une pièce passe aussi dans sa fiche : résumé, auteur, extrait daté.
            mark = next((m for m in (MARKER, UNTICKED) if m in content), "")
            return fakes.card(found.group(1) if found else "", auteur=f"Dr {mark}".strip(),
                              resume=f"Pièce du dossier {mark}".strip(),
                              source_date=found.group(0) if found else "")
        if fakes.is_synthesis(request):
            return fakes.completion(SYNTHESIS)
        if "Instruction de modification" in body["messages"][-1]["content"]:
            return fakes.completion(SYNTHESIS)
        return fakes.completion({fid: ANSWERS.get(fid, {"value": "", "source_quote": ""})
                                 for fid in fakes.schema_ids(request)})


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "template").mkdir()
    (tmp_path / "forms").mkdir()
    (tmp_path / "template" / "Form_Test.json").write_text(json.dumps(TEMPLATE), encoding="utf-8")
    make_acroform(tmp_path / "forms" / "Form_Test.pdf",
                  [("lastName", "text", {}), ("diagnosis", "text", {}), ("beginDate", "text", {})])
    services = Services()
    fakes.install(monkeypatch, lambda request: services.handler(request))
    monkeypatch.setattr(orchestrator, "VALID_FORM_IDS", {"Test"})
    monkeypatch.setattr(orchestrator, "CASES_ENABLED", True)
    # Chaque test part d'une table de jobs vide : les cas en attente sont bornés.
    monkeypatch.setattr(orchestrator, "JOBS", {})
    return TestClient(orchestrator.app), services


def _files():
    return [("report_files", (name, b"%PDF-1.4 " + name.encode(), "application/pdf")) for name in DOCS]


def _create(client, famille="maladie", date_debut=DEBUT) -> tuple[str, dict]:
    resp = client.post("/cases", files=_files(),
                       data={"form_id": "Test", "famille": famille, "date_debut": date_debut})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return body["job_id"], {"X-Job-Token": body["token"]}


def _pieces(client, job_id, auth) -> dict[str, dict]:
    resp = client.get(f"/cases/{job_id}/pieces", headers=auth)
    assert resp.status_code == 200, resp.text
    return {p["filename"]: p for p in resp.json()["pieces"]}


def _select(client, job_id, auth, ids) -> httpx.Response:
    return client.post(f"/cases/{job_id}/selection", json={"retenues": ids}, headers=auth)


def _default(pieces: dict[str, dict]) -> list[str]:
    return [p["id"] for p in pieces.values() if p["retenue"]]


# --- Parcours complet -------------------------------------------------------

def test_full_case_flow(api):
    client, services = api
    job_id, auth = _create(client)
    status = client.get(f"/status/{job_id}", headers=auth).json()
    assert status["status"] == "awaiting_selection"
    assert any("05_scan.pdf" in w for w in status["warnings"])

    pieces = _pieces(client, job_id, auth)
    assert [p["id"] for p in pieces.values()] == ["p01", "p02", "p03", "p04", "p05"]
    consult, ancien, note, urgences, scan = (pieces[n] for n in DOCS)
    assert consult["date_document"] == "05.03.2026" and consult["date_trouvee"]
    assert (consult["groupe"], consult["retenue"]) == ("retenue", True)
    assert (urgences["groupe"], urgences["retenue"]) == ("retenue", True)          # le jour même
    assert (ancien["groupe"], ancien["retenue"]) == ("ecartee", False)
    assert ancien["raison"]["texte"] == "antérieure à la date de début"
    assert (note["groupe"], note["retenue"], note["raison"]["texte"]) == ("a_decider", False, "sans date : au choix du médecin")
    assert (scan["lisible"], scan["groupe"]) == (False, "ecartee")
    assert "markdown" not in json.dumps(pieces) and "Hernie discale" not in json.dumps(pieces, ensure_ascii=False)

    # Avant le choix : ni champs, ni PDF, ni chat.
    assert client.get(f"/fields/{job_id}", headers=auth).status_code == 404
    assert client.get(f"/cases/{job_id}/selection", headers=auth).status_code == 409

    # Le médecin garde la proposition et ajoute la note sans date.
    resp = _select(client, job_id, auth, _default(pieces) + [note["id"]])
    assert resp.status_code == 200 and resp.json()["retenues"] == 3
    status = client.get(f"/status/{job_id}", headers=auth).json()
    assert status["status"] == "completed", status["message"]
    assert status["duration_s"] is not None and "fiches_pieces" in status["timings"]

    fields = {f["id"]: f for f in client.get(f"/fields/{job_id}", headers=auth).json()["fields"]}
    assert fields["1.2"]["value"] == "M54.5" and fields["1.2"]["grounding"] == "verified"
    assert client.get(f"/download/{job_id}", headers=auth).status_code == 200
    pdf = read_fields(Path(orchestrator.JOBS[job_id]["file_path"]))
    assert pdf["diagnosis"]["V"] == "M54.5" and pdf["beginDate"]["V"] == "01.03.2026"

    sheet = client.get(f"/cases/{job_id}/selection", headers=auth).json()
    assert (sheet["famille"], sheet["date_debut"], sheet["formulaire"]) == ("maladie", DEBUT, "Test")
    rows = {r["nom"]: r for r in sheet["pieces"]}
    assert rows["03_note.pdf"] == {"nom": "03_note.pdf", "date": None, "date_trouvee": False, "type": "consultation",
                                   "retenue": True, "raison": "sans date : au choix du médecin", "choix": "médecin"}
    assert (rows["02_rapport_ancien.pdf"]["retenue"], rows["02_rapport_ancien.pdf"]["choix"]) == (False, "règle")
    assert rows["01_consultation.pdf"]["choix"] == "règle"
    # Jamais le texte des pièces, ni leur résumé.
    dumped = json.dumps(sheet, ensure_ascii=False)
    assert PATIENT not in dumped and "Lombalgie" not in dumped and "resume" not in dumped

    # Une sélection ne se refait pas.
    assert _select(client, job_id, auth, _default(pieces)).status_code == 409


def test_central_guarantee_nothing_from_a_piece_left_out_reaches_the_model(api):
    """
    Un marqueur propre à chaque pièce laissée de côté, dans son texte et dans sa
    fiche (résumé, auteur, extrait daté) : plus aucune requête ne le porte après
    la sélection. Deux cas : la pièce écartée par la règle, et une pièce
    pré-retenue que le médecin décoche.
    """
    client, services = api
    job_id, auth = _create(client)
    pieces = _pieces(client, job_id, auth)
    ancien, urgences = pieces["02_rapport_ancien.pdf"], pieces["04_urgences.pdf"]
    # Les pièces ont bien été lues, et leur fiche porte le marqueur : le test vérifie quelque chose.
    for mark, piece in ((MARKER, ancien), (UNTICKED, urgences)):
        assert any(mark in body for _, body in services.requests)
        assert all(mark in piece[k] for k in ("resume", "auteur", "source_date")), piece
        assert piece["date_trouvee"] is True
    assert ancien["retenue"] is False and urgences["retenue"] is True

    before = len(services.requests)
    chosen = [i for i in _default(pieces) if i != urgences["id"]]       # le médecin décoche les urgences
    assert _select(client, job_id, auth, chosen).status_code == 200
    assert client.get(f"/status/{job_id}", headers=auth).json()["status"] == "completed"
    # Chat, synthèse régénérée et affinée, re-run : tout ce qui interroge le modèle ensuite.
    assert client.post("/chat", json={"job_id": job_id, "message": "Antécédents ?"}, headers=auth).status_code == 200
    assert client.post(f"/synthesis/{job_id}/generate", headers=auth).status_code == 200
    assert client.post(f"/synthesis/{job_id}/refine", json={"instruction": "Tout inclure"},
                       headers=auth).status_code == 200
    assert client.post(f"/rerun/{job_id}", headers=auth).status_code == 200
    assert client.get(f"/status/{job_id}", headers=auth).json()["status"] == "completed"

    after = services.requests[before:]
    kinds = {urlsplit(url).path.rsplit("/", 1)[-1] for url, _ in after}
    assert {"embed", "rerank", "completions"} <= kinds
    left_out = (MARKER, "Hernie discale", UNTICKED, "chute dans l'escalier")
    leaks = [url for url, body in after if any(m in body for m in left_out)]
    assert not leaks, leaks
    # Le texte laissé de côté n'est plus en mémoire, ni dans l'index.
    job = orchestrator.JOBS[job_id]
    assert "_case_texts" not in job
    kept = json.dumps(job["_source_documents"], ensure_ascii=False)
    assert "Lombalgie" in kept and not any(m in kept for m in left_out)
    indexed = orchestrator.chroma_client.get_collection(f"col_{job_id}").get()["documents"]
    assert indexed and not any(m in chunk for chunk in indexed for m in left_out)
    sheet = {r["nom"]: r for r in client.get(f"/cases/{job_id}/selection", headers=auth).json()["pieces"]}
    assert (sheet["04_urgences.pdf"]["retenue"], sheet["04_urgences.pdf"]["choix"]) == (False, "médecin")
    assert sheet["02_rapport_ancien.pdf"]["date"] == "12.06.2019"
    # Les fiches des pièces laissées de côté sont vidées ; la liste reste lisible.
    after_choice = _pieces(client, job_id, auth)
    for name in ("02_rapport_ancien.pdf", "04_urgences.pdf"):
        piece = after_choice[name]
        assert (piece["resume"], piece["auteur"], piece["source_date"]) == (None, None, None)
        assert piece["date_document"] and piece["type"] and piece["raison"]["texte"]
    assert after_choice["01_consultation.pdf"]["resume"]
    # Plus aucune trace des marqueurs dans le job en mémoire.
    stored = list(_strings(orchestrator.JOBS[job_id]))
    assert not [t for t in stored if any(m in t for m in left_out)]


def _strings(value):
    """Toutes les chaînes d'un objet en mémoire : clés, valeurs, listes, à toute profondeur."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, bytes):
        yield value.decode("utf-8", "replace")
    else:
        yield str(value)


def test_family_prompts_reach_the_model(api):
    client, services = api
    job_id, auth = _create(client, famille="accident")
    services.system_prompts.clear()
    _select(client, job_id, auth, _default(_pieces(client, job_id, auth)))
    synth = [p for p in services.system_prompts if "médecin expert" in p]
    extract = [p for p in services.system_prompts if p.startswith(prompts.SYSTEM_PROMPT_BATCH_EXTRACT)]
    assert synth and all(f"l'accident qui débute le {DEBUT}" in p for p in synth)
    assert extract and all("14. Le formulaire porte sur l'accident" in p for p in extract)

    # Invalidité : tout le dossier lisible, consignes classiques, date facultative.
    job_id, auth = _create(client, famille="invalidite", date_debut="")
    pieces = _pieces(client, job_id, auth)
    assert all(p["retenue"] for p in pieces.values() if p["lisible"])
    services.system_prompts.clear()
    _select(client, job_id, auth, _default(pieces))
    assert prompts.SYSTEM_PROMPT_SYNTHESIS in services.system_prompts
    assert prompts.SYSTEM_PROMPT_BATCH_EXTRACT in services.system_prompts


def test_loss_of_earnings_offers_the_older_piece(api):
    client, _ = api
    job_id, auth = _create(client, famille="perte_de_gain", date_debut="2026-03-01")
    ancien = _pieces(client, job_id, auth)["02_rapport_ancien.pdf"]
    assert (ancien["groupe"], ancien["retenue"]) == ("a_decider", False)
    assert ancien["raison"]["texte"] == "antérieure à la date de début : au choix du médecin"
    assert client.get(f"/cases/{job_id}/pieces", headers=auth).json()["date_debut"] == DEBUT


def test_a_model_failure_on_one_piece_does_not_fail_the_case(api):
    client, services = api
    services.fail_card_for = {"01_consultation.pdf"}
    job_id, auth = _create(client)
    status = client.get(f"/status/{job_id}", headers=auth).json()
    assert status["status"] == "awaiting_selection"
    assert any("sans fiche" in w for w in status["warnings"])
    consult = _pieces(client, job_id, auth)["01_consultation.pdf"]
    assert (consult["fiche_lue"], consult["date_trouvee"], consult["groupe"]) == (False, False, "a_decider")


def test_selection_is_validated(api):
    client, _ = api
    job_id, auth = _create(client)
    pieces = _pieces(client, job_id, auth)
    assert _select(client, job_id, auth, ["p99"]).status_code == 400
    assert _select(client, job_id, auth, [pieces["05_scan.pdf"]["id"]]).status_code == 400   # illisible
    assert _select(client, job_id, auth, []).status_code == 400
    assert _select(client, job_id, {"X-Job-Token": "faux"}, ["p01"]).status_code == 403
    assert client.get(f"/cases/{job_id}/pieces", headers={"X-Job-Token": "faux"}).status_code == 403
    assert client.get(f"/cases/{job_id}/pieces").status_code == 403
    assert client.get("/cases/inconnu/pieces", headers=auth).status_code == 404


@pytest.mark.parametrize("data, detail", [
    ({"famille": "voyage", "date_debut": DEBUT}, "Famille"),
    ({"famille": "maladie", "date_debut": ""}, "requise"),
    ({"famille": "accident", "date_debut": "32.13.2026"}, "invalide"),
    ({"famille": "maladie", "date_debut": DEBUT, "form_id": "Autre"}, "Formulaire"),
    ({"famille": "maladie", "date_debut": "31.12.2999"}, "futur"),
    ({"famille": "maladie", "date_debut": "01.01.0001"}, "trop ancienne"),
    ({"famille": "accident", "date_debut": "31.12.1899"}, "trop ancienne"),
])
def test_case_creation_is_validated(api, data, detail):
    client, _ = api
    resp = client.post("/cases", files=_files(), data={"form_id": "Test", **data})
    assert resp.status_code == 400 and detail in resp.json()["detail"]


def test_a_start_date_tomorrow_in_zurich_is_refused_today_is_accepted(api):
    client, _ = api
    today = piece_cards.today_local()
    tomorrow = (today + timedelta(days=1)).strftime("%d.%m.%Y")
    resp = client.post("/cases", files=_files(), data={"form_id": "Test", "famille": "accident",
                                                       "date_debut": tomorrow})
    assert resp.status_code == 400 and resp.json()["detail"] == "La date de début est dans le futur."
    _create(client, famille="accident", date_debut=today.strftime("%d.%m.%Y"))
    _create(client, famille="accident", date_debut="01.01.1900")         # borne basse acceptée


def test_waiting_cases_are_limited(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(orchestrator, "MAX_WAITING_CASES", 2)
    first, auth = _create(client)
    _create(client)
    resp = client.post("/cases", files=_files(), data={"form_id": "Test", "famille": "maladie", "date_debut": DEBUT})
    assert resp.status_code == 429 and resp.json()["detail"].startswith("Trop de dossiers en attente de choix")
    # Le parcours classique n'est pas concerné.
    assert client.post("/process-form", files=_files()[:1], data={"form_id": "Test"}).status_code == 200
    # Un cas choisi ou abandonné libère sa place.
    assert client.post(f"/cases/{first}/abandon", headers=auth).status_code == 200
    third, auth = _create(client)
    _select(client, third, auth, _default(_pieces(client, third, auth)))
    _create(client)


def test_a_case_waiting_for_the_choice_has_no_synthesis_chat_or_rerun(api):
    client, services = api
    job_id, auth = _create(client)
    before = len(services.requests)
    assert client.get(f"/synthesis/{job_id}", headers=auth).status_code == 404
    assert client.post(f"/synthesis/{job_id}/generate", headers=auth).status_code == 404
    assert client.post(f"/synthesis/{job_id}/refine", json={"instruction": "x"}, headers=auth).status_code == 404
    assert client.post(f"/synthesis/{job_id}/update", json={"synthesis": {}}, headers=auth).status_code == 404
    assert client.post(f"/rerun/{job_id}", headers=auth).status_code == 404
    assert client.post("/chat", json={"job_id": job_id, "message": "?"}, headers=auth).status_code == 404
    assert client.get(f"/fields/{job_id}", headers=auth).status_code == 404
    assert client.get(f"/download/{job_id}", headers=auth).status_code == 400
    assert len(services.requests) == before                             # rien n'est parti vers le modèle
    assert client.get(f"/status/{job_id}", headers=auth).json()["status"] == "awaiting_selection"


def test_two_files_with_the_same_base_name_give_two_pieces(api):
    """« a/rapport.pdf » et « b/rapport.pdf » d'un ZIP : le second n'écrase pas le premier."""
    client, services = api
    services.texts_by_content = {
        b"premier": "# Consultation\n\nLausanne, le 05.03.2026\n\nPremier rapport.",
        b"second": "# Contrôle\n\nLausanne, le 09.03.2026\n\nSecond rapport.",
    }
    files = [("report_files", ("a/rapport.pdf", b"%PDF-1.4 premier", "application/pdf")),
             ("report_files", ("b/rapport.pdf", b"%PDF-1.4 second", "application/pdf"))]
    resp = client.post("/cases", files=files, data={"form_id": "Test", "famille": "maladie", "date_debut": DEBUT})
    job_id, auth = resp.json()["job_id"], {"X-Job-Token": resp.json()["token"]}
    pieces = _pieces(client, job_id, auth)
    assert len(pieces) == 2
    assert sorted(p["date_document"] for p in pieces.values()) == ["05.03.2026", "09.03.2026"]

    # Même correction pour le parcours classique : les deux textes sont lus.
    services.requests.clear()
    assert client.post("/process-form", files=files, data={"form_id": "Test"}).status_code == 200
    names = [re.search(r'filename="([^"]+)"', body).group(1) for url, body in services.requests
             if url.endswith("/extract")]
    assert len(names) == 2 and len(set(names)) == 2, names


def test_a_waiting_case_can_be_abandoned_and_is_erased_at_once(api):
    client, _ = api
    job_id, auth = _create(client)
    assert client.post(f"/cases/{job_id}/abandon", headers={"X-Job-Token": "faux"}).status_code == 403
    assert client.post(f"/cases/{job_id}/abandon", headers=auth).status_code == 200
    assert job_id not in orchestrator.JOBS and not (orchestrator.JOBS_DIR / job_id).exists()
    assert client.get(f"/cases/{job_id}/pieces", headers=auth).status_code == 404

    # Une fois la sélection faite, le cas suit le parcours normal : plus d'abandon.
    job_id, auth = _create(client)
    _select(client, job_id, auth, _default(_pieces(client, job_id, auth)))
    assert client.post(f"/cases/{job_id}/abandon", headers=auth).status_code == 409


def test_pieces_are_not_listed_before_they_are_read(api):
    client, _ = api
    orchestrator.JOBS["lecture" * 4] = {"status": "processing", "token": "t",
                                        "_case": {"form_id": "Test", "famille": "maladie",
                                                  "date_debut": DEBUT, "pieces": []}}
    try:
        assert client.get(f"/cases/{'lecture' * 4}/pieces", headers={"X-Job-Token": "t"}).status_code == 409
    finally:
        orchestrator.JOBS.pop("lecture" * 4)


# --- Rien de durable ----------------------------------------------------------

def test_uploads_are_deleted_once_read_and_a_waiting_case_expires(api):
    client, _ = api
    job_id, auth = _create(client)
    tmp_dir = orchestrator.JOBS_DIR / job_id
    assert not any(tmp_dir.glob("*.pdf"))
    assert "_case_texts" in orchestrator.JOBS[job_id]
    orchestrator.JOBS[job_id]["completed_at"] = time.time() - orchestrator.JOB_RETENTION_SECONDS - 1
    orchestrator._purge_expired_jobs()
    assert job_id not in orchestrator.JOBS


# --- Sur les services configurés uniquement ----------------------------------

def test_the_case_flow_only_calls_the_configured_services(api, monkeypatch):
    client, services = api
    attempts = []

    def _no_network(self, address, *args, **kwargs):
        attempts.append(address)
        raise OSError("réseau interdit pendant ce test")
    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)

    job_id, auth = _create(client)
    _select(client, job_id, auth, _default(_pieces(client, job_id, auth)))
    client.post("/chat", json={"job_id": job_id, "message": "?"}, headers=auth)
    client.post(f"/rerun/{job_id}", headers=auth)
    assert client.get(f"/status/{job_id}", headers=auth).json()["status"] == "completed"

    allowed = {urlsplit(u).netloc for u in (orchestrator.MARKER_URL, orchestrator.TEI_URL, orchestrator.VLLM_URL)}
    hosts = {urlsplit(url).netloc for url, _ in services.requests}
    assert hosts and hosts <= allowed, hosts - allowed
    assert not attempts, attempts


# --- Journaux sans données patient -------------------------------------------

def test_case_logs_hold_no_file_name_text_name_or_date(api, caplog):
    caplog.set_level(logging.DEBUG)
    client, services = api
    services.fail_card_for = {"03_note.pdf"}
    job_id, auth = _create(client, famille="perte_de_gain")
    pieces = _pieces(client, job_id, auth)
    _select(client, job_id, auth, _default(pieces) + [pieces["02_rapport_ancien.pdf"]["id"]])
    client.get(f"/cases/{job_id}/selection", headers=auth)
    assert caplog.records
    logged = caplog.text
    for name in DOCS:
        assert name not in logged and name.rsplit(".", 1)[0] not in logged
    for secret in (PATIENT, "Lucie", "Lombalgie", "Hernie", MARKER, DEBUT, "05.03.2026", "12.06.2019", "1985"):
        assert secret not in logged, secret


# --- Drapeau ------------------------------------------------------------------

def test_routes_do_not_exist_when_the_flag_is_off(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(orchestrator, "CASES_ENABLED", False)
    job_id = "a" * 32
    assert client.post("/cases", files=_files(), data={"form_id": "Test", "famille": "maladie",
                                                       "date_debut": DEBUT}).status_code == 404
    assert client.post("/cases").status_code == 404                     # même sans corps valide
    assert client.get(f"/cases/{job_id}/pieces").status_code == 404
    assert client.post(f"/cases/{job_id}/selection", json={"retenues": []}).status_code == 404
    assert client.get(f"/cases/{job_id}/selection").status_code == 404
    assert client.post(f"/cases/{job_id}/abandon").status_code == 404
    assert client.get("/health").json()["cases"] is False
    monkeypatch.setattr(orchestrator, "CASES_ENABLED", True)
    assert client.get("/health").json()["cases"] is True


def test_case_routes_need_the_api_key(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(orchestrator, "API_KEY", "cle-de-test")
    assert client.post("/cases", files=_files(), data={"form_id": "Test", "famille": "maladie",
                                                       "date_debut": DEBUT}).status_code == 403
    assert client.get("/cases/x/pieces").status_code == 403
    assert "cases" not in client.get("/health").json()
