"""
Oui/non sans trace dans le dossier : laissé vide sur les formulaires nouveaux.

Sur les questionnaires d'assurance ajoutés en 0.5.0, le modèle répondait
« non » aux questions que le dossier ne traite pas (essai du 08.12 sur les
dossiers inventés). Un « non » plausible passe ; une case vide se voit. La
règle ne touche que les formulaires sans dossier d'évaluation (`_verified`
faux) : les 21 formulaires éprouvés gardent leur comportement, et la référence
de non-régression (21/21) reste valable.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import pytest

import app as orchestrator
import extraction
from core.fields import fold, is_yes_no, is_yes_no_answer
from core.provenance import SourceIndex

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "template"

YES_NO = {"id": "1.1", "type": "choice", "options": ["non", "oui"], "option_values": ["0", "1"]}
CHECKBOX = {"id": "1.2", "type": "bool", "options": ["On", "Off"]}
TEXT = {"id": "1.3"}
DOSSIER = SourceIndex([{"filename": "consultation.pdf",
                        "markdown": "Patient non-fumeur. Tension artérielle 148/88 mmHg."}])


def _annotate(results: list[dict], drop: bool) -> list[dict]:
    fields = {f["id"]: f for f in (YES_NO, CHECKBOX, TEXT)}
    orchestrator._annotate_confidence(results, DOSSIER, {}, fields, drop_untraced_yes_no=drop)
    return results


def _answer(fid: str, value: str, quote: str) -> dict:
    return {"id": fid, "result": {"value": value, "source_quote": quote}}


@pytest.mark.parametrize("field, expected", [
    (YES_NO, True),
    (CHECKBOX, True),
    ({"type": "choice", "options": ["non", "oui (= Major RF)", "indéterminé"]}, True),
    ({"type": "choice", "options": ["No", "Yes"]}, True),                 # questionnaire en anglais
    ({"type": "choice", "options": ["no", "oui"]}, True),                 # libellés mélangés du PDF
    ({"type": "choice", "options": ["non", "oui, pendant", "oui, après", "oui, avant"]}, True),
    ({"type": "choice", "options": ["normal", "anormal"]}, False),
    ({"type": "choice", "options": ["non", "actuelle", "antécédent"]}, False),
    (TEXT, False),
])
def test_is_yes_no(field, expected):
    assert is_yes_no(field) is expected


@pytest.mark.parametrize("value, expected", [
    ("non", True), ("Oui (= Major RF)", True), ("No", True), ("oui, pendant", True),
    ("inconnu", False), ("autre", False), ("Pas d'airbag", False),
])
def test_only_a_yes_or_no_answer_counts(value, expected):
    field = {"type": "choice", "options": ["non", "oui", "inconnu", "autre", "Pas d'airbag"]}
    assert is_yes_no_answer(value, field) is expected


def test_untraced_yes_no_is_left_empty_on_a_new_form():
    results = _annotate([
        _answer("1.1", "non", "Pas de complication connue."),   # citation introuvable
        _answer("1.2", "oui", "Le patient fume la pipe."),      # citation introuvable
        _answer("1.3", "160/95", "Pas dans le dossier."),       # texte : jamais vidé
    ], drop=True)

    first, second, text = (r["result"] for r in results)
    assert first["value"] == "" and first["raw_value"] == "non" and first["untraced_dropped"]
    assert "grounding" not in first and first["source_quote"] == ""
    assert second["value"] == ""
    assert text["value"] == "160/95" and text["grounding"] == "unverified"


def test_traced_yes_no_is_kept_on_a_new_form():
    result = _annotate([_answer("1.1", "non", "Patient non-fumeur.")], drop=True)[0]["result"]
    assert result["value"] == "non"
    assert result["grounding"] != "unverified"


def test_verified_forms_keep_untraced_answers():
    result = _annotate([_answer("1.1", "non", "Pas de complication connue.")], drop=False)[0]["result"]
    assert result["value"] == "non"
    assert result["grounding"] == "unverified"


def test_untraced_unknown_is_kept_on_a_new_form():
    """« inconnu » est une réponse honnête, jamais citée : la règle ne vise que oui et non."""
    field = {"id": "2.1", "type": "choice", "options": ["non", "oui", "inconnu"]}
    results = [_answer("2.1", "inconnu", "")]
    orchestrator._annotate_confidence(results, DOSSIER, {}, {"2.1": field}, drop_untraced_yes_no=True)
    assert results[0]["result"]["value"] == "inconnu"


# --- Comportement de bout en bout, sur les vrais templates -------------------
# Le « modèle » répond « non » à chaque oui/non, avec une citation absente du
# dossier : exactement le cas visé. On passe par `_extract_fields`, partagé par
# le pipeline et le re-run, avec les templates du dépôt.

def _templates(verified: bool) -> dict[str, dict]:
    out = {}
    for path in sorted(TEMPLATE_DIR.glob("Form_*.json")):
        template = json.loads(path.read_text(encoding="utf-8"))
        if bool(template.get("_verified", True)) is verified and not template.get("_hidden"):
            out[path.stem.removeprefix("Form_")] = template
    return out


VERIFIED = _templates(verified=True)
NEW = _templates(verified=False)


def _no_option(field: dict) -> str:
    if field.get("type") == "bool":
        return "non"
    return next(o for o in field["options"] if fold(o).split()[0].strip("(:,") in {"non", "no"})


def _run_untraced_no(monkeypatch, form_id: str, template: dict) -> tuple[dict, dict]:
    async def fake_extract_batch(client, url, model, batch, build_messages, sem):
        return [{"id": f["id"], "result": ({"value": _no_option(f), "source_quote": "Aucune mention."}
                                           if is_yes_no(f) else {"value": "", "source_quote": ""})}
                for f in batch]

    monkeypatch.setattr(extraction, "extract_batch", fake_extract_batch)
    documents = [{"filename": "consultation.pdf", "markdown": "Consultation de contrôle. Rien à signaler."}]
    results = asyncio.run(orchestrator._extract_fields(
        None, "test-job-0000", form_id, template, None, 0, None, documents, lambda *_: None))
    fields = {str(f["id"]): f for f in orchestrator.prepare_fields(template)}
    yes_no = {str(r["id"]): r["result"] for r in results
              if "result" in r and is_yes_no(fields.get(str(r["id"]), {}))}
    return yes_no, fields


def test_the_two_template_sets_are_the_expected_ones():
    assert len(VERIFIED) == 21
    assert not orchestrator.drops_untraced_yes_no({})          # `_verified` absent : éprouvé
    assert all(not orchestrator.drops_untraced_yes_no(t) for t in VERIFIED.values())
    assert all(orchestrator.drops_untraced_yes_no(t) for t in NEW.values())


@pytest.mark.parametrize("form_id", sorted(VERIFIED))
def test_verified_forms_still_answer_untraced_yes_no(monkeypatch, form_id):
    yes_no, _ = _run_untraced_no(monkeypatch, form_id, VERIFIED[form_id])
    for fid, result in yes_no.items():
        assert result["value"], f"{form_id} {fid} vidé"
        assert result["grounding"] == "unverified" and not result.get("untraced_dropped")


def test_the_verified_check_is_not_vacuous(monkeypatch):
    """Les 21 formulaires comptent bien des oui/non : le test ci-dessus en vérifie plus de cent."""
    total = sum(len(_run_untraced_no(monkeypatch, f, t)[0]) for f, t in VERIFIED.items())
    assert total >= 100


@pytest.mark.parametrize("form_id", ["LCA_IncapaciteTravail_EN", "LCA_Mobiliere_MICI", "AI_RapportMedical_Moins20ans"])
def test_new_forms_leave_untraced_yes_no_empty(monkeypatch, form_id):
    yes_no, _ = _run_untraced_no(monkeypatch, form_id, NEW[form_id])
    assert yes_no
    for fid, result in yes_no.items():
        assert result["value"] == "" and result["untraced_dropped"], f"{form_id} {fid} gardé"


# --- Les 21 formulaires éprouvés ne changent pas ----------------------------
# Empreinte de chaque template éprouvé. Elle ne change que si le template
# change : une modification voulue se reporte ici, avec une nouvelle évaluation
# (eval/regression.py), puisque la référence 21/21 a été mesurée sur ces
# templates-là.
VERIFIED_SNAPSHOT = Path(__file__).parent / "verified_templates.json"


def _fingerprint(path: Path) -> str:
    """Empreinte du contenu, indépendante de la mise en forme et des fins de ligne."""
    canonical = json.dumps(json.loads(path.read_text(encoding="utf-8")), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_the_21_verified_templates_are_untouched():
    snapshot = json.loads(VERIFIED_SNAPSHOT.read_text(encoding="utf-8"))["sha256"]
    verified = {p.stem.removeprefix("Form_"): p for p in sorted(TEMPLATE_DIR.glob("Form_*.json"))
                if json.loads(p.read_text(encoding="utf-8")).get("_verified")}

    assert sorted(verified) == sorted(snapshot), "liste des formulaires éprouvés modifiée"
    assert len(verified) == 21
    changed = [f for f, p in verified.items() if _fingerprint(p) != snapshot[f]]
    assert not changed, f"templates éprouvés modifiés : {changed}"
