"""
Outils du catalogue : liste medForms et reprise du travail rédigé à la main.

Régénérer un template ne doit perdre aucune décision écrite : une question, un
champ écarté (`computed`), un libellé d'option corrigé.
"""

from __future__ import annotations

import json

from tools.gen_catalog import parse_list
from tools.gen_template import _existing_meta, _load_existing, parse_xfa_fields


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


_GROUP_XML = """<template xmlns="http://www.xfa.org/schema/xfa-template/3.3/">
<subform name="form1"><subform name="page1">
  <draw name="lbl" x="75.6mm" y="22.1mm" w="9mm" h="4.2mm"><value><text>non</text></value></draw>
  <draw name="lbl" x="94.5mm" y="22.1mm" w="5mm" h="4.2mm"><value><text>oui</text></value></draw>
  <exclGroup name="copied" x="69.1mm" y="22.1mm">
    <field name="light" x="0mm" w="6.2mm" h="4.2mm"><ui><checkButton/></ui><items><text>0</text></items></field>
    <field name="medium" x="18.9mm" w="6.2mm" h="4.2mm"><ui><checkButton/></ui><items><text>1</text></items></field>
  </exclGroup>
  <exclGroup name="headers" x="69.1mm" y="60mm">
    <field name="no" x="0mm" w="6.2mm" h="4.2mm"><ui><checkButton/></ui><items><text>0</text></items></field>
    <field name="yes" x="18.9mm" w="6.2mm" h="4.2mm"><ui><checkButton/></ui><items><text>1</text></items></field>
  </exclGroup>
  <exclGroup name="unknown" x="69.1mm" y="90mm">
    <field name="light" x="0mm" w="6.2mm" h="4.2mm"><ui><checkButton/></ui><items><text>0</text></items></field>
    <field name="medium" x="18.9mm" w="6.2mm" h="4.2mm"><ui><checkButton/></ui><items><text>1</text></items></field>
  </exclGroup>
</subform></subform></template>"""


def test_radio_labels_come_from_the_printed_text():
    """Le texte imprimé à droite du bouton fait foi, pas son nom (copié d'un autre groupe)."""
    fields = {f["name"]: f for f in parse_xfa_fields(_GROUP_XML, label_buttons=True)}

    assert fields["copied"]["options"] == ["non", "oui"]
    # Rien d'imprimé à côté : en-têtes de colonne « non | oui », le nom no/yes suffit.
    assert fields["headers"]["options"] == ["non", "oui"]
    # Ni texte ni nom fiable : sans options plutôt qu'à contresens.
    assert fields["unknown"]["options"] == []
    assert fields["unknown"]["button_values"] == ["0", "1"]

    unlabeled = {f["name"]: f for f in parse_xfa_fields(_GROUP_XML)}
    assert unlabeled["copied"]["options"] == []


def test_metadata_survive_regeneration(tmp_path):
    """Titre, catégorie, `_verified` et `_hidden` repris du template ; `_reviewed` est recalculé."""
    template = tmp_path / "Form_X.json"
    template.write_text(json.dumps({
        "_generated_from": "x.pdf", "_reviewed": True, "_medforms_code": "medforms.1_fr",
        "_title": "Titre", "_category": "LAI", "_verified": True, "_hidden": "raison",
        "fields": [], "_recipient_by_canton": {"BE": {}},
    }), encoding="utf-8")

    assert _existing_meta(template) == {
        "_medforms_code": "medforms.1_fr", "_title": "Titre", "_category": "LAI", "_verified": True,
        "_hidden": "raison"}
    assert _existing_meta(tmp_path / "absent.json") == {}
