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

import hashlib
import json
from pathlib import Path

import pytest

import app as orchestrator
from core.fields import is_yes_no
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
    ({"type": "choice", "options": ["normal", "anormal"]}, False),
    ({"type": "choice", "options": ["non", "actuelle", "antécédent"]}, False),
    (TEXT, False),
])
def test_is_yes_no(field, expected):
    assert is_yes_no(field) is expected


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


def test_the_pipeline_drops_only_for_new_forms():
    """Le drapeau vient du template : `_verified` absent ou vrai → rien n'est vidé."""
    source = Path(orchestrator.__file__).read_text(encoding="utf-8")
    assert 'drop_untraced_yes_no=not template.get("_verified", True)' in source


# --- Les 21 formulaires éprouvés ne changent pas ----------------------------
# Empreinte de chaque template éprouvé. Elle ne change que si le template
# change : une modification voulue se reporte ici, avec une nouvelle évaluation
# (eval/regression.py), puisque la référence 21/21 a été mesurée sur ces
# templates-là.
VERIFIED_SNAPSHOT = Path(__file__).parent / "verified_templates.json"


def _fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_21_verified_templates_are_untouched():
    snapshot = json.loads(VERIFIED_SNAPSHOT.read_text(encoding="utf-8"))["sha256"]
    verified = {p.stem.removeprefix("Form_"): p for p in sorted(TEMPLATE_DIR.glob("Form_*.json"))
                if json.loads(p.read_text(encoding="utf-8")).get("_verified")}

    assert sorted(verified) == sorted(snapshot), "liste des formulaires éprouvés modifiée"
    assert len(verified) == 21
    changed = [f for f, p in verified.items() if _fingerprint(p) != snapshot[f]]
    assert not changed, f"templates éprouvés modifiés : {changed}"
