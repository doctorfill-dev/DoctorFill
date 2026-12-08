"""
tools/smoke_forms.py — Contrôle rapide de chaque formulaire publié, sans modèle.

Pour chaque formulaire que /forms proposerait : le template se lit, le PDF
vierge est là, chaque champ du template existe dans le PDF (couche AcroForm),
et un remplissage avec des valeurs factices passe par le code de production
(`_fill_pdf`) et se relit dans le PDF produit.

Ne demande ni GPU, ni réseau, ni dossier : à lancer dans l'image construite,
avant de la mettre en service, pour vérifier qu'elle contient bien les PDF :

    docker run --rm --network none --entrypoint python doctorfill/orchestrator:<tag> \\
        -m tools.smoke_forms

Code de sortie : 0 si tout passe, 1 sinon (ou si aucun formulaire n'est publié).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

# Avant l'import de app : ses répertoires de travail sont créés au chargement, et
# il refuse de se charger sans clé API (aucun serveur n'est lancé ici).
_scratch = Path(tempfile.mkdtemp(prefix="doctorfill-smoke-"))
for _name in ("JOBS_DIR", "STATS_DIR", "DEBUG_LOG_DIR"):
    os.environ.setdefault(_name, str(_scratch / _name.lower()))
os.environ.setdefault("ALLOW_NO_API_KEY", "true")
os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pikepdf  # noqa: E402

import app as orchestrator  # noqa: E402
from core.acroform import extract_acroform_field_names  # noqa: E402
from core.fields import is_recipient_field, prepare_fields  # noqa: E402


def _dummy_answer(field: dict) -> str:
    """Réponse factice du modèle, de la forme attendue pour le type du champ."""
    kind = field.get("type")
    options = field.get("options") or []
    if kind == "date":
        return "2026-03-15"
    if kind == "percent":
        return "50 %"
    if kind == "int":
        return "12"
    if kind == "sex":
        return "féminin"
    if kind == "bool":
        return "Oui"
    if kind == "choice" and options:
        return options[-1]
    return f"Essai {field['id']}"


_FF_RADIO = 1 << 15


def _acroform_fields(path: Path) -> dict[str, tuple[str | None, bool]]:
    """Nom complet → (/V renseignée ou None, groupe radio ?) de chaque champ terminal."""
    fields: dict[str, tuple[str | None, bool]] = {}

    def walk(objs, prefix: str, inherited_ft=None, inherited_ff=0) -> None:
        for obj in objs:
            t = obj.get("/T")
            name = f"{prefix}.{t}" if prefix and t is not None else (str(t) if t is not None else prefix)
            ft = obj.get("/FT", inherited_ft)
            ff = int(obj.get("/Ff", inherited_ff))
            if obj.get("/Kids") is not None and obj.get("/FT") is None:
                walk(obj.Kids, name, ft, ff)
                continue
            v = obj.get("/V")
            value = str(v) if v is not None and str(v) not in ("", "/Off") else None
            fields[name] = (value, ft == "/Btn" and bool(ff & _FF_RADIO))

    with pikepdf.open(str(path)) as pdf:
        acroform = pdf.Root.get("/AcroForm")
        if acroform is not None and acroform.get("/Fields") is not None:
            walk(acroform.Fields, "")
    return fields


def check_form(form_id: str, work: Path) -> dict:
    """Résultat du contrôle d'un formulaire : champs, écrits, anomalies."""
    template = json.loads((Path("template") / f"Form_{form_id}.json").read_text(encoding="utf-8"))
    pdf = Path("forms") / f"Form_{form_id}.pdf"
    report = {"form": form_id, "title": template.get("_title", form_id), "problems": []}

    widgets = set(extract_acroform_field_names(pdf))
    targets = [f for f in template["fields"] if "id" in f]
    absent = [f["id"] for f in targets if f.get("acroform_name") not in widgets]
    if absent:
        report["problems"].append(f"{len(absent)} champ(s) absents du PDF : {absent[:5]}")

    fields = prepare_fields(template)
    report["fields"] = len(fields)
    if not fields:
        report["problems"].append("aucun champ soumis au modèle")
        return report

    results = [{"id": f["id"], "result": {"value": _dummy_answer(f), "source_quote": ""}}
               for f in fields]
    job_dir = work / form_id
    job_dir.mkdir(parents=True, exist_ok=True)
    try:
        output, form_type = orchestrator._fill_pdf("smoke-test", form_id, template, results, job_dir)
    except Exception as exc:  # noqa: BLE001 — tout échec de remplissage est un résultat
        report["problems"].append(f"remplissage en échec : {type(exc).__name__}: {exc}")
        return report

    acro = _acroform_fields(output)
    written = {name: value for name, (value, _) in acro.items() if value is not None}
    # Groupe radio sans options dans le template : le modèle répond en clair,
    # aucun bouton ne correspond, le champ reste vide. Connu, signalé à part.
    blind_radios = [f["id"] for f in fields
                    if not f.get("options") and acro.get(f["acroform_name"], (None, False))[1]]
    # Un champ texte doit se relire tel quel ; les cases et listes se relisent
    # sous forme d'état ou de valeur d'export, on vérifie seulement leur présence.
    # Le destinataire d'un formulaire AI vient de la table cantonale, qui écrase
    # la réponse du modèle : ces champs ne se relisent pas tels quels, à raison.
    by_canton = bool(template.get("_recipient_by_canton"))
    text_fields = [f for f in fields
                   if f.get("type") in (None, "text") and f["id"] not in blind_radios
                   and not (by_canton and is_recipient_field(f))]
    unread = [f["id"] for f in text_fields if written.get(f["acroform_name"]) != f"Essai {f['id']}"]
    report["type"] = form_type
    report["written"] = sum(1 for f in fields if f["acroform_name"] in written)
    report["blind_radios"] = blind_radios
    if text_fields and len(unread) > len(text_fields) // 10:
        report["problems"].append(f"{len(unread)}/{len(text_fields)} champs texte non relus : {unread[:5]}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--forms", nargs="*", help="Sous-ensemble (défaut : tous les formulaires publiés)")
    parser.add_argument("--json", type=Path, help="Résultats détaillés")
    args = parser.parse_args(argv)

    published = sorted(orchestrator._scan_templates())
    selected = args.forms or published
    if not selected:
        print("Aucun formulaire publié : forms/ ou template/ vide.")
        return 1
    unknown = sorted(set(selected) - set(published))

    work = Path(tempfile.mkdtemp(prefix="doctorfill-smoke-fill-"))
    reports = [check_form(form_id, work) for form_id in selected if form_id in published]
    failed = [r for r in reports if r["problems"]]

    for r in reports:
        state = "ok" if not r["problems"] else "ÉCHEC : " + " ; ".join(r["problems"])
        if r.get("blind_radios"):
            state += f" (dont {len(r['blind_radios'])} bouton(s) radio sans libellé, jamais remplis)"
        print(f"{r['form']:<42}{r.get('fields', 0):>6} champs {r.get('written', 0):>6} écrits  {state}")
    for form_id in unknown:
        print(f"{form_id:<42}  non publié (template non relu ou PDF absent)")
    print(f"\n{len(reports) - len(failed)}/{len(reports)} formulaires ok, {len(unknown)} inconnus")

    if args.json:
        args.json.write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if failed or unknown else 0


if __name__ == "__main__":
    raise SystemExit(main())
