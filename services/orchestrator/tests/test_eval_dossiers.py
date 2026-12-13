"""
Les dossiers d'évaluation, de bout en bout, par l'API HTTP — modèle simulé.

Chaque dossier de `eval/dossiers/` (PDF réels, 4 à 12 documents : un par
formulaire du catalogue, plus quelques variantes) est soumis à /process-form
avec le script de non-régression lui-même (`eval/regression.py`), contre
l'application en mémoire. OCR, embeddings et LLM sont simulés ; le « modèle »
répond la vérité terrain dérivée des scénarios (`eval/truth.py`).

Ce que ça garantit à chaque merge, pour chaque dossier :
- le dossier traverse tout le pipeline sans erreur (upload, OCR, synthèse,
  extraction, remplissage, /fields, /download), documents illisibles et
  dossier trop long pour être transmis en entier compris ;
- une valeur juste en sortie du modèle arrive juste dans /fields *et* dans le
  PDF livré — normalisation, options, destinataire cantonal compris ;
- le script de non-régression note 100 % un modèle parfait, et détecte une
  valeur fausse, une valeur inventée et une non-réponse (sinon il ne
  protégerait de rien sur le DGX).

Ce qu'il ne garantit pas : la qualité du vrai modèle. C'est le rôle de
`eval/regression.py` contre le backend réel (voir docs/wiki/Tests.md).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import app as orchestrator
import extraction
from core.fields import normalize_value, prepare_fields
from tests import fakes
from tests.form_factory import build_hybrid_form, read_acroform

EVAL_DIR = Path(__file__).resolve().parents[3] / "eval"
sys.path.insert(0, str(EVAL_DIR))

import regression  # noqa: E402
import truth  # noqa: E402

SCENARIOS = truth.load_scenarios()
DOSSIERS = sorted(SCENARIOS)
FORMS = sorted({s.form for s in SCENARIOS.values()})


class DossierServices:
    """OCR rendant le markdown du dossier, LLM répondant la vérité terrain."""

    def __init__(self):
        self.dossier = ""
        self.texts: dict[str, str] = {}
        self.answers: dict[str, str] = {}
        self.fail_ocr = False

    def use(self, dossier: str, corrupt: set[str] = frozenset(),
            extra: dict[str, str] | None = None) -> None:
        """`corrupt` : champs répondus faux ; `extra` : réponses hors vérité terrain."""
        self.dossier = dossier
        self.texts = {d["filename"]: d["markdown"] for d in truth.dossier_documents(dossier)}
        self.dates = truth.piece_dates(dossier)
        expected = truth.derive_truth(dossier)
        self.answers = {fid: ("valeur fausse" if fid in corrupt else exp.expected)
                        for fid, exp in expected.items()}
        self.answers.update(extra or {})

    def handler(self, request):
        path = request.url.path
        if path.endswith("/extract"):
            if self.fail_ocr:
                return httpx.Response(500, json={"detail": "échec"})
            text = self.texts.get(fakes.uploaded_filename(request))
            if text is None:                        # document illisible du dossier
                return httpx.Response(500, json={"detail": "Erreur lors de l'extraction du PDF."})
            return httpx.Response(200, json={"markdown": text})
        if path.endswith("/embed"):
            return fakes.embed_response(request)
        if path.endswith("/rerank"):
            return fakes.rerank_response(request)
        if fakes.is_piece_card(request):            # tri par date : la date déclarée par le scénario
            return fakes.card(self.dates.get(fakes.piece_card_filename(request), ""))
        if fakes.is_synthesis(request):
            return fakes.completion({"patient": {}, "diagnostics": [], "incapacites_travail": []})
        return fakes.completion({fid: {"value": self.answers.get(fid, ""), "source_quote": ""}
                                 for fid in fakes.schema_ids(request)})


@pytest.fixture(scope="module")
def form_pdfs(tmp_path_factory):
    """Un PDF hybride de test par formulaire, construit une fois pour le module."""
    root = tmp_path_factory.mktemp("catalogue")
    for form_id in FORMS:
        build_hybrid_form(truth.load_template(form_id), root / "forms" / f"Form_{form_id}.pdf")
    return root / "forms"


@pytest.fixture
def api(form_pdfs, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "template").symlink_to(truth.TEMPLATES_DIR, target_is_directory=True)
    (tmp_path / "forms").symlink_to(form_pdfs, target_is_directory=True)
    monkeypatch.setattr(orchestrator, "VALID_FORM_IDS", set(FORMS))
    services = DossierServices()
    fakes.install(monkeypatch, lambda request: services.handler(request))
    return TestClient(orchestrator.app), services


def _no_wait(_seconds: float) -> None:
    return None


@pytest.mark.parametrize("dossier", DOSSIERS)
def test_dossier_size_selects_the_intended_context_mode(dossier):
    """Le dossier long doit vraiment passer par les extraits, les autres tenir en entier."""
    docs = truth.dossier_documents(dossier)
    assert docs, "dossier vide"
    tokens = extraction.estimate_tokens(extraction.full_documents_text(docs))
    if SCENARIOS[dossier].mode == "extraits":
        assert tokens > extraction.FULL_CONTEXT_MAX_TOKENS * 1.15, tokens
    else:
        assert tokens <= extraction.FULL_CONTEXT_MAX_TOKENS, tokens


@pytest.mark.parametrize("dossier", DOSSIERS)
def test_perfect_model_scores_perfectly_through_the_api(api, dossier):
    client, services = api
    services.use(dossier)
    result = regression.run_form(client, dossier, truth.dossier_pdfs(dossier), sleep=_no_wait)

    assert result["status"] == "completed", result.get("message")
    assert result["errors"] == 0
    wrong = [d for d in result["details"] if not d["match"]]
    assert result["truth_fields"] >= 5
    assert not wrong, wrong[:3]
    assert result["invented"] == 0 and result["non_answers"] == 0 and result["non_answers_erased"] == 0
    assert result["anterior_found"] == 0, result["anterior_details"]
    assert result["pdf_mismatches"] == 0, result["pdf_details"][:3]
    # Durées par étape, publiées par /status : de quoi expliquer un dossier lent.
    assert {"ocr_embed_pipeline", "rag_extraction", "xfa_injection", "total"} <= set(result["timings"])
    # Un document illisible est écarté et signalé, sans faire échouer le job.
    for name, _nature in SCENARIOS[dossier].illisibles:
        assert any(name in w for w in result["warnings"]), result["warnings"]

    # Le PDF livré porte les mêmes valeurs que /fields.
    job = orchestrator.JOBS[result["job_id"]]
    pdf = client.get(f"/download/{result['job_id']}", params={"token": job["token"]})
    assert pdf.status_code == 200
    out = Path(job["file_path"])
    acro = read_acroform(out)
    template = truth.load_template(truth.form_of(dossier))
    by_id = {str(f["id"]): f for f in template["fields"] if "id" in f}
    for fid, exp in truth.derive_truth(dossier).items():
        field = by_id[fid]
        written = acro.get(field["acroform_name"])
        assert written is not None and truth.matches(exp.expected, normalize_value(written, field),
                                                     exp.tolerance), \
            f"{fid} ({field['name']}) : attendu {exp.expected!r}, PDF {written!r}"


def test_regression_gate_detects_a_wrong_value_and_a_failed_job(api, tmp_path):
    client, services = api
    form_id = "LAA_MoyensAuxiliaires"           # un seul dossier pour ce formulaire
    baseline = tmp_path / "baseline.json"
    argv = ["--forms", form_id, "--baseline", str(baseline), "--parallel", "1"]

    services.use(form_id)
    assert regression.main(argv + ["--update-baseline"], client=client) == 0
    reference = json.loads(baseline.read_text(encoding="utf-8"))
    assert reference["forms"][form_id]["accuracy"] == 1.0

    assert regression.main(argv, client=client) == 0

    # Deux valeurs fausses : au-delà de la tolérance d'un champ, la porte se ferme.
    corrupt = set(sorted(truth.derive_truth(form_id))[:2])
    services.use(form_id, corrupt=corrupt)
    report = tmp_path / "report.md"
    assert regression.main(argv + ["--report", str(report)], client=client) == 1
    assert "❌" in report.read_text(encoding="utf-8")

    # Des valeurs dans des champs que le dossier ne renseigne pas (fax, case postale).
    absent = truth.derive_absent(form_id)
    assert len(absent) >= 2
    services.use(form_id, extra={fid: "50" for fid in absent})
    assert regression.main(argv + ["--report", str(report)], client=client) == 1
    assert "valeur(s) inventée(s)" in report.read_text(encoding="utf-8")

    services.fail_ocr = True
    assert regression.main(argv, client=client) == 2


def test_non_answers_are_counted_even_once_erased(api):
    """Effacées par la normalisation, les non-réponses restent comptées : c'est ce
    qui distingue un champ vidé de son bruit d'un champ que le modèle ne trouve plus."""
    client, services = api
    form_id = "LCA_IncapaciteTravail"
    truth_ids = set(truth.derive_truth(form_id)) | set(truth.derive_absent(form_id))
    others = [str(f["id"]) for f in prepare_fields(truth.load_template(form_id))
              if str(f["id"]) not in truth_ids and not f.get("type")][:3]
    services.use(form_id, extra={fid: "Non mentionné dans le dossier" for fid in others})
    result = regression.run_form(client, form_id, truth.dossier_pdfs(form_id), sleep=_no_wait)

    assert result["non_answers_erased"] == 3
    assert result["non_answers"] == 0                      # rien de tel dans le PDF
    assert result["correct"] == result["truth_fields"]


def test_score_flags_non_answers_and_invented_values():
    exp = truth.Expectation
    payload = [
        {"id": "1.1", "value": "Dupont"},
        {"id": "1.2", "value": "N/A"},                                      # écrite
        {"id": "1.3", "value": "", "raw_value": "non mentionné"},           # effacée
        {"id": "1.4", "value": "021 555 00 00"},                            # inventée
        {"id": "1.5", "value": ""},                                         # vide, comme il faut
    ]
    result = truth.score({"1.1": exp("Dupont", "exact", "patient")}, payload,
                         {"1.4": exp("", "empty", "coordonnees"), "1.5": exp("", "empty", "coordonnees")})
    assert result["accuracy"] == 1.0
    assert (result["non_answers"], result["non_answers_erased"]) == (1, 1)
    assert (result["invented"], result["absent_fields"]) == (1, 2)
    assert result["invented_details"] == [{"id": "1.4", "category": "coordonnees", "extracted": "021 555 00 00"}]


@pytest.mark.parametrize("dossier", DOSSIERS)
def test_absent_fields_are_extracted_and_never_expected(dossier):
    absent = truth.derive_absent(dossier)
    extracted = {str(f["id"]) for f in prepare_fields(truth.load_template(truth.form_of(dossier)))}
    assert set(absent) <= extracted
    assert not set(absent) & set(truth.derive_truth(dossier))


@pytest.mark.parametrize("dossier, fid", [("LAA_CertificatMedical_Suva", "1.10"),
                                          ("Prescription_EnseignementDiabete", "1.7")])
def test_pdf_check_ignores_the_recipient_the_template_fills_itself(dossier, fid):
    """
    #50, mesure de main : 3 écarts PDF / /fields, tous des faux positifs. Le bloc
    du destinataire porte l'adresse officielle de l'assureur, posée par le
    template (`preset`) et jamais demandée au modèle : /fields n'a rien à dire.
    """
    template = truth.load_template(truth.form_of(dossier))
    field = next(f for f in template["fields"] if str(f.get("id")) == fid)
    assert "#@#" in field["preset"]
    acroform = {field["acroform_name"]: field["preset"]}
    assert truth.pdf_mismatches(dossier, [], acroform) == []

    # La même chaîne dans une remarque extraite reste un défaut.
    remark = next(f for f in prepare_fields(template) if f.get("name") == "input"
                  and not truth.is_recipient_field(f))
    acroform[remark["acroform_name"]] = field["preset"]
    assert [d["id"] for d in truth.pdf_mismatches(dossier, [], acroform)] == [str(remark["id"])]


def test_pdf_check_catches_the_canton_table_overwriting_the_patient(api, monkeypatch):
    """
    Le patient neuchâtelois d'AI_ReadaptationRente : appliquée par nom seul, la
    table cantonale remplaçait son adresse par celle de l'office AI, le GLN du
    médecin par celui de l'office et les remarques par « exaddress#@#… ».
    /fields restait juste : seule la lecture du PDF livré le voit.
    """
    import core.fields

    client, services = api
    dossier = "AI_ReadaptationRente"
    assert SCENARIOS[dossier].patient.canton == "NE"
    services.use(dossier)
    monkeypatch.setattr(core.fields, "is_recipient_field", lambda field: True)
    result = regression.run_form(client, dossier, truth.dossier_pdfs(dossier), sleep=_no_wait)

    assert result["correct"] == result["truth_fields"]               # /fields ne voit rien
    wrong = {d["id"] for d in result["pdf_details"]}
    assert {"2.5", "2.6", "2.7", "10.1"} <= wrong                    # adresse du patient, GLN
    assert any("#@#" in d["pdf"] for d in result["pdf_details"])      # remarques
    assert regression.compare([result], None)


def test_a_fourth_period_copied_from_the_third_is_not_delivered(api):
    """
    #50, mesure de main : sur trois périodes, le modèle remplissait la n°4 avec
    5.20 = 100, 5.22 = 50, 5.23 = 20.04.2026, la date de début et le taux de la n°3.
    Ces valeurs ne doivent atteindre ni /fields ni le PDF.
    """
    client, services = api
    dossier = "LCA_IncapaciteTravail__periodes"
    copied = {"5.20": "100", "5.22": "50", "5.23": "20.04.2026"}
    services.use(dossier, extra=copied)
    result = regression.run_form(client, dossier, truth.dossier_pdfs(dossier), sleep=_no_wait)

    assert result["invented"] == 0, result["invented_details"]
    assert result["correct"] == result["truth_fields"]                  # la n°3 reste juste
    job = orchestrator.JOBS[result["job_id"]]
    fields = {f["id"]: f for f in client.get(f"/fields/{result['job_id']}",
                                             params={"token": job["token"]}).json()["fields"]}
    assert all(not fields[fid]["value"] and fields[fid]["raw_value"] == value for fid, value in copied.items())
    acro = read_acroform(Path(job["file_path"]))
    by_id = {str(f["id"]): f for f in truth.load_template("LCA_IncapaciteTravail")["fields"] if "id" in f}
    assert not any(acro.get(by_id[fid]["acroform_name"]) for fid in copied)


def test_a_remark_on_a_second_period_that_does_not_exist_is_not_delivered(api):
    """#50, mesure de main : une seule période, mais 9.3 (remarque de la n°2) remplie."""
    client, services = api
    dossier = "LAA_CertificatMedical_Suva__document-illisible"
    services.use(dossier, extra={"9.3": "Suite à un accident de travail"})
    result = regression.run_form(client, dossier, truth.dossier_pdfs(dossier), sleep=_no_wait)

    assert result["invented"] == 0, result["invented_details"]
    assert result["correct"] == result["truth_fields"]


def test_variants_cover_what_issue_50_asked_for():
    # Trois périodes, attestées de la plus récente à la plus ancienne : le formulaire
    # les veut dans l'ordre chronologique, la quatrième reste vide.
    periodes = truth.derive_truth("LCA_IncapaciteTravail__periodes")
    assert [periodes[f].expected for f in ("5.4", "5.10", "5.16")] == ["50 %", "100 %", "50 %"]
    assert {"5.22", "5.23", "5.24"} <= set(truth.derive_absent("LCA_IncapaciteTravail__periodes"))

    # Patient retraité : ni téléphone, ni e-mail, ni employeur, ni incapacité.
    absent = truth.derive_absent("LAMal_RapportInitial__sans-reponse")
    assert {"1.8", "1.9", "1.11", "1.13", "4.4", "4.10", "4.16", "4.22"} <= set(absent)
    assert "1.18" not in absent                                      # remarque libre

    # Documents illisibles : présents dans l'envoi, absents du texte du dossier.
    dossier = "LAA_CertificatMedical_Suva__document-illisible"
    sent = {p.name for p in truth.dossier_pdfs(dossier)}
    read = {d["filename"] for d in truth.dossier_documents(dossier)}
    assert len(sent - read) == 2


def test_absent_fields_cover_unattested_incapacity_periods():
    # Deux périodes attestées sur les quatre du formulaire : n°3 et n°4 restent vides.
    absent = truth.derive_absent("LAMal_RapportInitial")
    assert {"4.13", "4.16", "4.19", "4.22"} <= set(absent)
    assert not {"4.4", "4.10"} & set(absent)


def test_gate_flags_invented_values_and_written_non_answers():
    base = {"forms": {"F": {"correct": 10, "truth_fields": 10, "errors": 0,
                            "invented": 0, "non_answers": 0}}}
    ok = {"form": "F", "status": "completed", "correct": 10, "truth_fields": 10, "errors": 0}
    assert regression.compare([{**ok, "invented": 1, "non_answers": 0}], base) == []   # bruit toléré
    assert regression.compare([{**ok, "invented": 2, "non_answers": 0}], base)
    assert regression.compare([{**ok, "invented": 0, "non_answers": 1}], base)
    # Référence antérieure à ces mesures : pas de comparaison.
    old = {"forms": {"F": {"correct": 10, "truth_fields": 10, "errors": 0}}}
    assert regression.compare([{**ok, "invented": 5, "non_answers": 5}], old) == []


def test_report_breaks_a_slow_dossier_down_by_stage():
    """#50 : LAA_Physiotherapie à 287 s au lieu de 118 s, sans moyen de savoir où."""
    result = {"form": "LAA_Physiotherapie", "status": "completed", "correct": 15, "truth_fields": 15,
              "filled": 37, "fields": 58, "invented": 0, "absent_fields": 2, "non_answers": 0,
              "non_answers_erased": 0, "errors": 0, "pdf_mismatches": 0, "details": [], "seconds": 287.0,
              "timings": {"ocr_embed_pipeline": 6.0, "medical_synthesis": 201.0, "rag_extraction": 61.0,
                          "xfa_injection": 2.0, "total": 270.0}}
    report = regression.report_markdown([result], [], None)
    assert "| LAA_Physiotherapie | 287 s | 6 s | 201 s | 61 s | 2 s | 17 s |" in report


def test_gate_tolerates_one_field_of_noise():
    base = {"forms": {"F": {"correct": 10, "truth_fields": 10, "errors": 0}}}
    one_off = [{"form": "F", "status": "completed", "correct": 9, "truth_fields": 10, "errors": 0}]
    assert regression.compare(one_off, base, max_global_drop=0.2) == []
    two_off = [{"form": "F", "status": "completed", "correct": 8, "truth_fields": 10, "errors": 0}]
    assert regression.compare(two_off, base, max_global_drop=0.2)


# --- Tri par date : dossier avec antécédents avant la date de début ---------

ANTERIEUR = "LCA_IncapaciteTravail__anterieur"


def test_anterior_dossier_is_built_as_intended():
    """Chaque date déclarée est dans sa pièce ; les fragments anciens, seulement dans les pièces anciennes."""
    from core.pieces import date_in_text
    from core.selection import parse_date, preselectionner

    scenario = SCENARIOS[ANTERIEUR]
    docs = {d["filename"]: d["markdown"] for d in truth.dossier_documents(ANTERIEUR)}
    dates = truth.piece_dates(ANTERIEUR)
    assert set(dates) == set(docs)
    for name, when in dates.items():
        assert not when or date_in_text(parse_date(when), docs[name]), name
    debut = parse_date(scenario.date_debut)
    older = {n for n, w in dates.items() if w and parse_date(w) < debut}
    assert older == {"05_episode-depressif-2023.pdf", "06_arthroscopie-genou-2024.pdf"}
    for marker in truth.derive_anterior(ANTERIEUR):
        holders = {n for n, text in docs.items() if marker.lower() in text.lower()}
        assert holders and holders <= older, (marker, holders)
    # La vérité terrain se trouve dans les pièces retenues d'office.
    fiches = [{"id": n, "date_document": w or None, "date_trouvee": bool(w)} for n, w in dates.items()]
    groups = {p["id"]: p["groupe"] for p in preselectionner(fiches, scenario.famille, scenario.date_debut)}
    assert {n for n, g in groups.items() if g == "a_decider"} == older | {"07_courrier-employeur.pdf"}
    retained = truth.SourceIndex([{"filename": n, "markdown": docs[n]} for n, g in groups.items()
                                  if g == "retenue"])
    for fid, exp in truth.derive_truth(ANTERIEUR).items():
        needle = "".join(c for c in exp.expected if c.isdigit()) if exp.tolerance == "percent" else exp.expected
        assert retained.find(needle, whole_words=True), (fid, exp.expected)


def test_anterior_dossier_through_the_case_routes(api, monkeypatch):
    client, services = api
    monkeypatch.setattr(orchestrator, "CASES_ENABLED", True)
    services.use(ANTERIEUR)
    result = regression.run_case(client, ANTERIEUR, truth.dossier_pdfs(ANTERIEUR), sleep=_no_wait)

    assert result["status"] == "completed", result.get("message")
    assert result["form"] == ANTERIEUR + regression.CASE_SUFFIX
    assert (result["piece_dates_correct"], result["piece_dates_total"]) == (9, 9)
    assert (result["pieces_retained"], result["pieces"]) == (6, 9)
    assert result["correct"] == result["truth_fields"] and result["invented"] == 0
    assert result["anterior_found"] == 0 and result["pdf_mismatches"] == 0
    # Les pièces anciennes n'ont pas été soumises au remplissage.
    job = orchestrator.JOBS[result["job_id"]]
    assert {d["filename"] for d in job["_source_documents"]}.isdisjoint(
        {"05_episode-depressif-2023.pdf", "06_arthroscopie-genou-2024.pdf", "07_courrier-employeur.pdf"})
    report = regression.report_markdown([result], [], None)
    assert "dates des pièces **9/9** justes" in report


def test_anterior_measure_catches_an_older_fact_in_the_form(api):
    """Un modèle qui reprend l'épisode de 2023 dans le formulaire : la mesure le voit, la porte se ferme."""
    client, services = api
    template = truth.load_template(truth.form_of(ANTERIEUR))
    # Début de la période d'incapacité n°2 : le formulaire n'en a qu'une à recevoir.
    field = next(str(f["id"]) for f in template["fields"]
                 if f.get("xml_path", "").endswith("unemployabilityS1Struct[1]/beginDate"))
    assert field in truth.derive_absent(ANTERIEUR)
    services.use(ANTERIEUR, extra={field: "06.03.2023"})
    result = regression.run_form(client, ANTERIEUR, truth.dossier_pdfs(ANTERIEUR), sleep=_no_wait)
    assert result["anterior_found"] == 1
    assert result["anterior_details"][0]["markers"] == "06.03.2023"
    base = {"forms": {ANTERIEUR: {"correct": result["correct"], "truth_fields": result["truth_fields"],
                                  "errors": 0, "invented": 5, "non_answers": 0, "anterior_found": 0}}}
    assert any("information antérieure" in p for p in regression.compare([result], base))
    assert "Information antérieure à la date de début" in regression.report_markdown([result], [], None)
