"""
Outils du catalogue : liste medForms et reprise du travail rédigé à la main.

Régénérer un template ne doit perdre aucune décision écrite : une question, un
champ écarté (`computed`), un libellé d'option corrigé.
"""

from __future__ import annotations

import json

from tools.gen_catalog import parse_list
from tools.gen_template import _load_existing


def test_parse_list_reads_title_and_category(tmp_path):
    catalogue = tmp_path / "catalog.txt"
    catalogue.write_text(
        "# commentaire\n"
        "\n"
        "medforms.40.10.5030_fr  AI_MoyensAuxiliaires  | Rapport médical: Moyens auxiliaires | LAI\n"
        "medforms.20.10.25.5010_fr  Adressage_Angiologie\n"
        "medforms.1_fr  Trop  de colonnes\n",
        encoding="utf-8")

    assert parse_list(catalogue) == [
        ("medforms.40.10.5030_fr", "AI_MoyensAuxiliaires", "Rapport médical: Moyens auxiliaires", "LAI"),
        ("medforms.20.10.25.5010_fr", "Adressage_Angiologie", "", ""),
    ]


def test_manual_skips_survive_regeneration(tmp_path):
    template = tmp_path / "Form_X.json"
    template.write_text(json.dumps({"fields": [
        {"comments": "Section 1"},
        {"id": "1.1", "name": "total", "xml_path": "root/page1/total",
         "acroform_name": "root[0].page1[0].total[0]", "computed": ""},
        {"id": "1.2", "name": "weight", "xml_path": "root/page1/weight",
         "acroform_name": "root[0].page1[0].weight[0]", "question": "Quel est le poids ?"},
        {"id": "1.3", "name": "blank", "xml_path": "root/page1/blank",
         "acroform_name": "root[0].page1[0].blank[0]", "question": ""},
    ]}), encoding="utf-8")

    index = _load_existing(template)

    assert index["root[0].page1[0].total[0]"]["computed"] == ""
    assert index["root[0].page1[0].weight[0]"]["question"] == "Quel est le poids ?"
    assert "root[0].page1[0].blank[0]" not in index
