"""
Vérité terrain dérivée des scénarios de test, pour les 21 formulaires.

`ground_truth.json` ne couvre qu'un formulaire (AI_ReadaptationRente) et a dû
être réaligné à la main à chaque régénération de template. Les dossiers de
`eval/dossiers/` sont, eux, générés à partir de scénarios structurés (patient,
médecin, incapacités, diagnostics) : la valeur attendue d'un champ se déduit
donc de sa structure medForms et de son nom, pour n'importe quel formulaire.

Seuls les faits effectivement présents dans le texte du dossier sont retenus :
un champ que le dossier ne documente pas ne peut pas être reproché au modèle.

Un dossier s'identifie par son nom : le formulaire pour les 21 dossiers de base,
`<formulaire>__<cas>` pour une variante (`dossiers/scenarios_cas.py`).

Utilisé par eval/regression.py (contre le vrai backend) et par les tests de
l'orchestrateur (services simulés) : les deux mesurent avec la même règle.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
REPO_DIR = EVAL_DIR.parent
ORCHESTRATOR_DIR = REPO_DIR / "services" / "orchestrator"
DOSSIERS_DIR = EVAL_DIR / "dossiers"
# PDF des variantes de dossiers, générés à la demande depuis leur scénario.
PDF_CACHE_DIR = Path(os.getenv("EVAL_PDF_CACHE", EVAL_DIR / "results" / "pdf"))
TEMPLATES_DIR = ORCHESTRATOR_DIR / "template"

for _path in (EVAL_DIR, ORCHESTRATOR_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from core.fields import (coding_systems, fold, is_null_like, is_recipient_field,  # noqa: E402
                         normalize_date, normalize_value, prepare_fields)
from core.provenance import SourceIndex, normalize  # noqa: E402

# (structure, champ) → (attribut du patient, tolérance)
_PATIENT = {
    "lastName": ("nom", "exact"), "firstName": ("prenom", "exact"),
    "birthDate": ("naissance", "date"), "sex": ("sexe", "exact"), "ssn": ("avs", "alnum"),
    "street": ("rue", "fuzzy"), "zip": ("npa", "exact"), "city": ("ville", "fuzzy"),
    "phone": ("tel", "phone"), "email": ("email", "exact"),
}
# Le fournisseur de prestations est le médecin traitant du scénario.
_PROVIDER = {
    "ean": ("gln", "alnum"), "zsr": ("rcc", "alnum"), "phone": ("tel", "phone"),
    "email": ("email", "exact"), "street": ("rue", "fuzzy"), "zip": ("npa", "exact"),
    "city": ("ville", "fuzzy"),
}

_INDEX = re.compile(r"\[(\d+)\]$")


@dataclass
class Expectation:
    expected: str
    tolerance: str
    category: str

    def as_dict(self) -> dict[str, str]:
        return {"expected": self.expected, "tolerance": self.tolerance, "category": self.category}


def load_scenarios() -> dict[str, Any]:
    """Scénarios par nom de dossier."""
    from dossiers import SCENARIOS
    return {s.dossier: s for s in SCENARIOS}


def form_of(dossier: str) -> str:
    """Formulaire que remplit un dossier."""
    return load_scenarios()[dossier].form


def dossier_documents(dossier: str) -> list[dict[str, str]]:
    """
    Texte des documents lisibles d'un dossier, tel que l'OCR le rendrait.

    Les 21 dossiers de base sont versionnés (markdown et PDF). Une variante se
    déduit de son scénario : son markdown est rendu à la demande, à l'identique
    de `gen_dossiers.py`.
    """
    scenario = load_scenarios()[dossier]
    if scenario.cas:
        from dossiers.render import documents
        return [{"filename": f"{name}.pdf", "markdown": markdown} for name, markdown in documents(scenario)]
    folder = DOSSIERS_DIR / dossier
    return [{"filename": md.with_suffix(".pdf").name, "markdown": md.read_text(encoding="utf-8")}
            for md in sorted(folder.glob("[0-9]*.md"))]


def dossier_pdfs(dossier: str) -> list[Path]:
    """
    PDF du dossier, documents illisibles compris.

    Ceux d'une variante sont générés (fpdf2) dans `PDF_CACHE_DIR`, et regénérés
    quand son markdown change.
    """
    scenario = load_scenarios()[dossier]
    if not scenario.cas:
        return sorted((DOSSIERS_DIR / dossier).glob("[0-9]*.pdf"))

    from dossiers.render import illegible_documents, illegible_pdf, to_pdf

    target = PDF_CACHE_DIR / dossier
    target.mkdir(parents=True, exist_ok=True)
    pdfs = []
    for doc in dossier_documents(dossier):
        pdf = target / doc["filename"]
        source = pdf.with_suffix(".md")
        if not pdf.exists() or not source.exists() or source.read_text(encoding="utf-8") != doc["markdown"]:
            to_pdf(doc["markdown"], pdf)
            source.write_text(doc["markdown"], encoding="utf-8")
        pdfs.append(pdf)
    for name, nature in illegible_documents(scenario):
        pdf = target / f"{name}.pdf"
        if not pdf.exists():
            illegible_pdf(nature, pdf)
        pdfs.append(pdf)
    return sorted(pdfs)


def load_template(form_id: str, templates_dir: Path = TEMPLATES_DIR) -> dict:
    return json.loads((templates_dir / f"Form_{form_id}.json").read_text(encoding="utf-8"))


def _segments(field: dict) -> list[str]:
    return [s for s in str(field.get("xml_path") or "").split("/") if s]


def _index(segment: str) -> int:
    match = _INDEX.search(segment)
    return int(match.group(1)) if match else 0


def _bare(segment: str) -> str:
    return _INDEX.sub("", segment)


def _candidates(scenario, fields: list[dict], coding: dict[str, str]) -> dict[str, Expectation]:
    """Valeur attendue de chaque champ que le scénario renseigne."""
    patient, medecin = scenario.patient, scenario.medecin
    truth: dict[str, Expectation] = {}
    diagnosis_rank = 0
    for field in fields:
        parts = _segments(field)
        if not parts:
            continue
        leaf_segment = parts[-1]
        leaf = _bare(leaf_segment)
        container = parts[-2] if len(parts) >= 2 else ""
        struct = _bare(container)
        fid = str(field["id"])

        if leaf == "treatmentCanton":
            truth[fid] = Expectation(patient.canton, "exact", "admin")
        elif struct == "patientS1Address" and leaf in _PATIENT and _index(leaf_segment) == 0:
            attr, tol = _PATIENT[leaf]
            truth[fid] = Expectation(getattr(patient, attr), tol, "patient")
        elif struct == "providerS1Address" and leaf in _PROVIDER and _index(leaf_segment) == 0:
            attr, tol = _PROVIDER[leaf]
            truth[fid] = Expectation(getattr(medecin, attr), tol, "medecin")
        elif struct == "unemployabilityS1Struct" and leaf in ("beginDate", "endDate", "percentageNum"):
            rank = _index(container)
            if rank < len(scenario.incapacites):
                begin, end, rate = scenario.incapacites[rank]
                value, tol = {"beginDate": (begin, "date"), "endDate": (end, "date"),
                              "percentageNum": (rate, "percent")}[leaf]
                truth[fid] = Expectation(value, tol, "incapacite")
        elif struct.endswith("diagnosisS1Struct") and leaf == "code" \
                and coding.get("/".join(parts[:-1])) != "CHOP":
            if diagnosis_rank < len(scenario.diagnostics):
                truth[fid] = Expectation(scenario.diagnostics[diagnosis_rank][0], "alnum", "diagnostic")
            diagnosis_rank += 1
        elif struct == "employerS1Address" and leaf in ("condensedName", "companyName"):
            truth[fid] = Expectation(patient.employeur, "fuzzy", "travail")
        elif leaf == "profession":
            truth[fid] = Expectation(patient.profession, "fuzzy", "travail")
        elif struct == "lawS1Struct" and leaf == "caseDate" and scenario.accident:
            truth[fid] = Expectation(scenario.accident.get("date", ""), "date", "accident")
    return {k: v for k, v in truth.items() if str(v.expected or "").strip()}


def derive_truth(dossier: str, templates_dir: Path = TEMPLATES_DIR) -> dict[str, Expectation]:
    """
    Vérité terrain d'un dossier : les champs extraits par le pipeline dont le
    scénario fixe la valeur, et que le dossier documente réellement.
    """
    scenario = load_scenarios()[dossier]
    template = load_template(scenario.form, templates_dir)
    fields = prepare_fields(template)
    index = SourceIndex(dossier_documents(dossier))
    truth = {}
    for fid, exp in _candidates(scenario, fields, coding_systems(template)).items():
        needle = exp.expected
        if exp.tolerance == "percent":
            needle = re.sub(r"\D", "", needle)
        if index.find(needle, whole_words=True) is not None:
            truth[fid] = exp
    return truth


# Coordonnées qu'aucun document du dossier ne donne : y écrire un numéro, c'est
# l'emprunter à une autre personne ou l'inventer.
_UNSTATED = {"fax": re.compile(r"\bfax\b"), "pobox": re.compile(r"\bcase postale\b|\bpostfach\b")}


def derive_absent(dossier: str, templates_dir: Path = TEMPLATES_DIR) -> dict[str, Expectation]:
    """
    Champs que le dossier laisse vides : toute valeur y est inventée.

    Seulement là où le scénario permet de l'affirmer :
    - les périodes d'incapacité au-delà de celles qu'attestent les documents
      (n°3 et n°4 quand il y en a deux), toutes si le scénario n'en a aucune
      à dessein ;
    - le fax et la case postale, qu'aucun document du dossier ne mentionne ;
    - ce que le scénario déclare absent (`absents`) : téléphone, e-mail,
      employeur du patient.
    Les blocs du destinataire, remplis par la table cantonale, sont exclus.
    """
    scenario = load_scenarios()[dossier]
    declared = set(scenario.absents)
    text = fold(" ".join(d["markdown"] for d in dossier_documents(dossier)))
    absent: dict[str, Expectation] = {}
    for field in prepare_fields(load_template(scenario.form, templates_dir)):
        parts = _segments(field)
        if len(parts) < 2 or is_recipient_field(field):
            continue
        leaf, container = _bare(parts[-1]), parts[-2]
        struct, fid = _bare(container), str(field["id"])
        if struct == "unemployabilityS1Struct":
            attested = len(scenario.incapacites)
            if (attested or "incapacites" in declared) and _index(container) >= attested:
                absent[fid] = Expectation("", "empty", "incapacite")
        elif struct == "patientS1Address" and leaf in ("phone", "email") \
                and {"phone": "tel", "email": "email"}[leaf] in declared:
            absent[fid] = Expectation("", "empty", "patient")
        elif struct == "employerS1Address" and leaf != "input" and "employeur" in declared:
            absent[fid] = Expectation("", "empty", "travail")
        elif leaf in _UNSTATED and not _UNSTATED[leaf].search(text):
            absent[fid] = Expectation("", "empty", "coordonnees")
    return absent


# ---------------------------------------------------------------------------
# Tri par date (docs/wiki/Tri-par-date.md)
# ---------------------------------------------------------------------------

_NUMBERED = re.compile(r"^\d+_")


def piece_dates(dossier: str) -> dict[str, str]:
    """
    Date de rédaction attendue de chaque pièce lisible, par nom de fichier ;
    "" pour une pièce sans date. Vide pour un dossier sans tri par date.
    """
    declared = load_scenarios()[dossier].dates_pieces
    if not declared:
        return {}
    return {d["filename"]: declared[_NUMBERED.sub("", d["filename"].rsplit(".", 1)[0])]
            for d in dossier_documents(dossier)}


def derive_anterior(dossier: str) -> tuple[str, ...]:
    """Fragments propres aux pièces antérieures à la date de début (`Scenario.anterieur`)."""
    return tuple(load_scenarios()[dossier].anterieur)


def anterior_found(fields_payload: list[dict], markers: tuple[str, ...]) -> list[dict[str, str]]:
    """
    Champs du formulaire qui reprennent une information antérieure à la date de
    début : un fragment propre aux pièces anciennes, à frontières de mot près.
    """
    found = []
    targets = [(m, f" {normalize(m)} ") for m in markers if normalize(m)]
    for f in fields_payload:
        value = str(f.get("value") or "")
        padded = f" {normalize(value)} "
        hits = [m for m, target in targets if target in padded]
        if hits:
            found.append({"id": str(f["id"]), "extracted": value, "markers": ", ".join(hits)})
    return found


# ---------------------------------------------------------------------------
# Comparaison
# ---------------------------------------------------------------------------

def _alnum(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", fold(text))


def _phone(text: str) -> str:
    digits = re.sub(r"\D", "", text)
    if digits.startswith("0041"):
        digits = "0" + digits[4:]
    elif digits.startswith("41") and len(digits) == 11:
        digits = "0" + digits[2:]
    return digits


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[0-9a-z]+", fold(text)))


def matches(expected: str, extracted: str, tolerance: str) -> bool:
    """La valeur extraite équivaut-elle à la valeur attendue ?"""
    if not str(extracted or "").strip():
        return False
    if tolerance == "date":
        return normalize_date(expected) == normalize_date(extracted)
    if tolerance == "alnum":
        return _alnum(expected) == _alnum(extracted)
    if tolerance == "phone":
        return _phone(expected) == _phone(extracted)
    if tolerance == "percent":
        exp, ext = re.search(r"\d+", expected), re.search(r"\d+", extracted)
        return bool(exp and ext) and int(exp.group()) == int(ext.group())
    if tolerance == "fuzzy":
        a, b = fold(expected), fold(extracted)
        if a in b or b in a:
            return True
        ta, tb = _tokens(a), _tokens(b)
        return bool(ta and tb) and len(ta & tb) / len(ta | tb) >= 0.6
    return fold(expected) == fold(extracted)


def score(truth: dict[str, Expectation], fields_payload: list[dict],
          absent: dict[str, Expectation] | None = None,
          anterior: tuple[str, ...] = ()) -> dict[str, Any]:
    """
    Compare le résultat de /fields à la vérité terrain.

    Deux défauts que la précision ne voit pas, parce qu'ils touchent des champs
    sans valeur attendue :
    - les non-réponses (« non mentionné », « N/A », « ... ») : écrites, elles
      partent dans le PDF ; effacées par la normalisation, elles disent combien
      de champs « remplis » n'étaient en fait que du bruit ;
    - les valeurs inventées, dans les champs que le dossier laisse vides (`absent`) ;
    - l'information antérieure à la date de début retrouvée dans le formulaire
      (`anterior`, dossiers du tri par date seulement).

    Returns:
        métriques (précision, taux de remplissage, erreurs, non-réponses, valeurs
        inventées) et détail par champ.
    """
    absent = absent or {}
    by_id = {str(f["id"]): f for f in fields_payload}
    details = []
    correct = 0
    for fid, exp in sorted(truth.items(), key=lambda kv: [int(p) for p in kv[0].split(".")]):
        got = str((by_id.get(fid) or {}).get("value") or "")
        ok = matches(exp.expected, got, exp.tolerance)
        correct += ok
        details.append({"id": fid, "category": exp.category, "expected": exp.expected,
                        "extracted": got, "match": ok,
                        "status": "ok" if ok else ("missing" if not got.strip() else "wrong")})
    filled = sum(1 for f in fields_payload if str(f.get("value") or "").strip())
    errors = sum(1 for f in fields_payload if f.get("error"))

    non_answers, erased = [], 0
    for f in fields_payload:
        value, raw = str(f.get("value") or "").strip(), str(f.get("raw_value") or "").strip()
        if value and is_null_like(value):
            non_answers.append({"id": str(f["id"]), "extracted": value})
        elif not value and raw and is_null_like(raw):
            erased += 1
    invented = []
    for fid, exp in sorted(absent.items(), key=lambda kv: [int(p) for p in kv[0].split(".")]):
        got = str((by_id.get(fid) or {}).get("value") or "").strip()
        if got and not is_null_like(got):
            invented.append({"id": fid, "category": exp.category, "extracted": got})

    anterior_hits = anterior_found(fields_payload, anterior)
    return {
        "truth_fields": len(truth),
        "correct": correct,
        "accuracy": round(correct / len(truth), 4) if truth else None,
        "fields": len(fields_payload),
        "filled": filled,
        "fill_rate": round(filled / len(fields_payload), 4) if fields_payload else None,
        "errors": errors,
        # Écrites dans le PDF / effacées par la normalisation avant le PDF.
        "non_answers": len(non_answers),
        "non_answers_erased": erased,
        "absent_fields": len(absent),
        "invented": len(invented),
        "anterior_found": len(anterior_hits),
        "details": details,
        "non_answer_details": non_answers,
        "invented_details": invented,
        "anterior_details": anterior_hits,
    }


# Valeur technique de la table cantonale (« exaddress#@#7601…#@#… ») : sa place est
# dans le bloc du destinataire, jamais dans une remarque ou une coordonnée.
_RECIPIENT_PAYLOAD = "#@#"


def pdf_mismatches(dossier: str, fields_payload: list[dict],
                   acroform: dict[str, str | None]) -> list[dict[str, str]]:
    """
    Champs dont le PDF livré ne porte pas ce qu'affiche /fields.

    /fields montre la réponse du modèle ; le PDF passe ensuite par les champs
    calculés et la table cantonale. C'est là qu'un patient neuchâtelois a reçu
    l'adresse de l'office AI à la place de la sienne, et le médecin le GLN de
    l'office : /fields restait juste, seul le PDF le montrait.

    Vérifié sur les champs de la vérité terrain que /fields remplit, et, sur les
    champs extraits hors destinataire, l'absence de la chaîne technique de la table.
    Les champs que le template remplit lui-même (`preset`, jamais demandés au
    modèle) n'en relèvent pas : le bloc du destinataire du formulaire y porte
    l'adresse officielle de l'assureur (Suva, diabètesuisse) sous cette forme.
    """
    template = load_template(form_of(dossier))
    by_id = {str(f["id"]): f for f in template.get("fields", []) if "id" in f}
    extracted = {str(f["id"]) for f in prepare_fields(template)}
    shown = {str(f["id"]): str(f.get("value") or "").strip() for f in fields_payload}
    out = []
    for fid, exp in derive_truth(dossier).items():
        field, value = by_id[fid], shown.get(fid, "")
        if not value:
            continue
        written = str(acroform.get(field.get("acroform_name")) or "")
        if not matches(value, normalize_value(written, field), exp.tolerance):
            out.append({"id": fid, "category": exp.category, "fields": value, "pdf": written})
    for fid in extracted:
        field = by_id[fid]
        written = str(acroform.get(field.get("acroform_name")) or "")
        if _RECIPIENT_PAYLOAD in written and not is_recipient_field(field):
            out.append({"id": fid, "category": "destinataire", "fields": shown.get(fid, ""), "pdf": written})
    return out
