"""tools/smoke_forms : le contrôle d'image passe sur un formulaire sain et voit un PDF manquant."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import tools.smoke_forms as smoke
from tests.form_factory import build_hybrid_form

ORCHESTRATOR = Path(__file__).resolve().parent.parent


def _install(tmp_path: Path, form_id: str) -> None:
    (tmp_path / "template").mkdir(exist_ok=True)
    source = ORCHESTRATOR / "template" / f"Form_{form_id}.json"
    shutil.copy(source, tmp_path / "template" / source.name)
    build_hybrid_form(json.loads(source.read_text(encoding="utf-8")),
                      tmp_path / "forms" / f"Form_{form_id}.pdf")


def test_smoke_passes_on_a_complete_form(tmp_path, monkeypatch):
    _install(tmp_path, "Medicament_Wegovy_Adultes")
    monkeypatch.chdir(tmp_path)
    report = smoke.check_form("Medicament_Wegovy_Adultes", tmp_path / "work")
    assert report["problems"] == []
    assert report["written"] == report["fields"] > 0
    assert smoke.main([]) == 0


def test_smoke_fails_without_any_form(tmp_path, monkeypatch, capsys):
    (tmp_path / "template").mkdir()
    monkeypatch.chdir(tmp_path)
    assert smoke.main([]) == 1
    assert "Aucun formulaire publié" in capsys.readouterr().out
