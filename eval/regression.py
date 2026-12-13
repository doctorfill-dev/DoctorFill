"""
Garde-fou qualité : les dossiers de test contre un backend réel, comparés à une référence.

Les tests de CI simulent le modèle : ils prouvent que la chaîne de traitement est
intacte, pas que le modèle trouve encore les bonnes valeurs. Une modification de
prompt, de découpage, de modèle ou de template peut dégrader l'extraction sans
casser un seul test. Ce script la mesure : il soumet chaque dossier de
`eval/dossiers/` à l'API, compare le résultat à la vérité terrain dérivée des
scénarios (`truth.py`), puis à la dernière référence validée (`baseline.json`).

Au-delà de la précision, il compte ce qu'elle ne voit pas : les non-réponses
(« non mentionné », « N/A »…) écrites ou effacées par la normalisation, les
valeurs inventées dans les champs que le dossier laisse vides, et les champs du
PDF livré qui diffèrent de /fields (lecture du PDF par pypdf).

    # Fixer la référence (sur main, après validation) :
    python eval/regression.py --api http://localhost:8080 --api-key $KEY --update-baseline

    # Vérifier une branche avant merge :
    python eval/regression.py --api http://localhost:8080 --api-key $KEY --report report.md

    # Sous-ensemble (un formulaire inclut ses variantes, ex. LCA_IncapaciteTravail__periodes) :
    python eval/regression.py ... --forms LCA_IncapaciteTravail AI_ReadaptationRente

Code de sortie : 0 sans régression, 1 en cas de régression, 2 si un dossier n'a
pas pu être traité (job en échec, délai dépassé, API injoignable).
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from truth import (derive_absent, derive_anterior, derive_truth, dossier_pdfs, form_of, load_scenarios,
                   pdf_mismatches, piece_dates, score)

BASELINE_PATH = Path(__file__).resolve().parent / "baseline.json"

# Tolérances par défaut. vLLM n'est pas strictement déterministe (ordre du batch
# continu), même à température 0 : un champ d'écart par formulaire est du bruit.
MAX_FIELD_DROP = 1
MAX_GLOBAL_DROP = 0.02


def read_acroform(data: bytes) -> dict[str, str | None] | None:
    """Valeurs AcroForm d'un PDF par nom complet ; None si pypdf n'est pas installé."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    fields = PdfReader(io.BytesIO(data)).get_fields() or {}
    return {name: (str(f["/V"]) if f.get("/V") is not None else None) for name, f in fields.items()}


def run_form(client: httpx.Client, dossier: str, pdfs: list[Path], poll_interval: float = 5.0,
             timeout: float = 1800.0, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Soumet un dossier, attend le résultat et le note, PDF livré compris."""
    started = time.monotonic()
    form_id = form_of(dossier)
    files = [("report_files", (p.name, p.read_bytes(), "application/pdf")) for p in pdfs]
    resp = client.post("/process-form", files=files, data={"form_id": form_id})
    if resp.status_code != 200:
        return {"form": dossier, "status": "rejected", "message": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    job = resp.json()
    job_id, token = job["job_id"], job.get("token", "")
    # Jeton en en-tête, jamais dans l'URL (journaux d'accès, #32).
    auth = {"X-Job-Token": token}
    status = _wait(client, job_id, auth, "completed", started, poll_interval, timeout, sleep)
    if status["status"] != "completed":
        return {"form": dossier, **status}
    return _collect(client, dossier, form_id, job_id, auth, status, started)


def _wait(client: httpx.Client, job_id: str, auth: dict[str, str], target: str, started: float,
          poll_interval: float, timeout: float, sleep: Callable[[float], None]) -> dict[str, Any]:
    """Interroge /status jusqu'au statut `target`, un échec ou le délai."""
    while True:
        status = client.get(f"/status/{job_id}", headers=auth).json()
        if status["status"] == target:
            return status
        if status["status"] == "failed":
            return {"status": "failed", "message": status.get("message")}
        if time.monotonic() - started > timeout:
            return {"status": "timeout", "message": f"> {timeout:.0f} s"}
        sleep(poll_interval)


def _collect(client: httpx.Client, dossier: str, form_id: str, job_id: str, auth: dict[str, str],
             status: dict[str, Any], started: float) -> dict[str, Any]:
    """Note un job terminé : /fields contre la vérité terrain, puis le PDF livré."""
    fields = client.get(f"/fields/{job_id}", headers=auth).json()["fields"]
    result = score(derive_truth(dossier), fields, derive_absent(dossier), derive_anterior(dossier))

    pdf = client.get(f"/download/{job_id}", headers=auth)
    if pdf.status_code != 200:
        mismatches = [{"id": "—", "category": "pdf", "fields": "", "pdf": f"HTTP {pdf.status_code}"}]
    else:
        try:
            acroform = read_acroform(pdf.content)
        except Exception as exc:                # PDF livré illisible : un défaut, pas un plantage
            mismatches = [{"id": "—", "category": "pdf", "fields": "", "pdf": f"illisible : {exc}"}]
        else:
            mismatches = None if acroform is None else pdf_mismatches(dossier, fields, acroform)
    result.update({
        "form": dossier,
        "form_id": form_id,
        # None : PDF non vérifié (pypdf absent).
        "pdf_mismatches": None if mismatches is None else len(mismatches),
        "pdf_details": mismatches or [],
        "status": "completed",
        "seconds": round(time.monotonic() - started, 1),
        # Durées par étape mesurées par le backend (absentes d'un backend plus ancien).
        "timings": status.get("timings") or {},
        "warnings": status.get("warnings", []),
        "job_id": job_id,
    })
    return result


CASE_SUFFIX = " [tri par date]"


def run_case(client: httpx.Client, dossier: str, pdfs: list[Path], poll_interval: float = 5.0,
             timeout: float = 1800.0, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """
    Même dossier, par le parcours « tri par date » (/cases, docs/wiki/Tri-par-date.md).

    La pré-sélection est acceptée telle quelle, comme un médecin qui ne change
    rien. En plus de la note habituelle : dates des pièces justes (fiche contre
    `dates_pieces`) et information antérieure retrouvée dans le formulaire.
    """
    started = time.monotonic()
    scenario = load_scenarios()[dossier]
    form_id, name = form_of(dossier), dossier + CASE_SUFFIX
    files = [("report_files", (p.name, p.read_bytes(), "application/pdf")) for p in pdfs]
    resp = client.post("/cases", files=files, data={"form_id": form_id, "famille": scenario.famille,
                                                    "date_debut": scenario.date_debut})
    if resp.status_code != 200:
        return {"form": name, "status": "rejected", "message": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    job = resp.json()
    job_id, auth = job["job_id"], {"X-Job-Token": job.get("token", "")}
    status = _wait(client, job_id, auth, "awaiting_selection", started, poll_interval, timeout, sleep)
    if status["status"] != "awaiting_selection":
        return {"form": name, **status}

    pieces = client.get(f"/cases/{job_id}/pieces", headers=auth).json()["pieces"]
    expected = piece_dates(dossier)
    dated = [p for p in pieces if p["lisible"] and p["filename"] in expected]
    right = [p for p in dated
             if (p["date_document"] if p["date_trouvee"] else "") == (expected[p["filename"]] or "")]
    chosen = [p["id"] for p in pieces if p["retenue"]]
    resp = client.post(f"/cases/{job_id}/selection", json={"retenues": chosen}, headers=auth)
    if resp.status_code != 200:
        return {"form": name, "status": "rejected", "message": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    status = _wait(client, job_id, auth, "completed", started, poll_interval, timeout, sleep)
    if status["status"] != "completed":
        return {"form": name, **status}
    result = _collect(client, dossier, form_id, job_id, auth, status, started)
    result.update({
        "form": name,
        "piece_dates_correct": len(right),
        "piece_dates_total": len(dated),
        "pieces_retained": len(chosen),
        "pieces": len(pieces),
        "piece_date_details": [{"piece": p["filename"], "expected": expected[p["filename"]] or "∅",
                                "extracted": p["date_document"] or "∅", "found": p["date_trouvee"]}
                               for p in dated if p not in right],
    })
    return result


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in results if r["status"] == "completed"]
    truth = sum(r["truth_fields"] for r in done)
    correct = sum(r["correct"] for r in done)
    return {
        "forms": len(results),
        "completed": len(done),
        "truth_fields": truth,
        "correct": correct,
        "accuracy": round(correct / truth, 4) if truth else None,
        "errors": sum(r["errors"] for r in done),
        "filled": sum(r["filled"] for r in done),
        "non_answers": sum(r.get("non_answers", 0) for r in done),
        "non_answers_erased": sum(r.get("non_answers_erased", 0) for r in done),
        "absent_fields": sum(r.get("absent_fields", 0) for r in done),
        "invented": sum(r.get("invented", 0) for r in done),
        "anterior_found": sum(r.get("anterior_found", 0) for r in done),
        "pdf_mismatches": sum(r.get("pdf_mismatches") or 0 for r in done),
        "pdf_checked": sum(1 for r in done if r.get("pdf_mismatches") is not None),
    }


def compare(results: list[dict[str, Any]], baseline: dict[str, Any] | None,
            max_field_drop: int = MAX_FIELD_DROP, max_global_drop: float = MAX_GLOBAL_DROP,
            min_accuracy: float | None = None) -> list[str]:
    """Régressions par rapport à la référence, en clair."""
    problems: list[str] = []
    reference = (baseline or {}).get("forms", {})
    for r in results:
        form = r["form"]
        if r["status"] != "completed":
            problems.append(f"{form} : job {r['status']} ({r.get('message')})")
            continue
        base = reference.get(form)
        if base is not None and r["correct"] < base["correct"] - max_field_drop:
            problems.append(f"{form} : {r['correct']}/{r['truth_fields']} champs justes "
                            f"(référence {base['correct']}/{base['truth_fields']})")
        # Le PDF ne dépend pas du modèle : tout écart avec /fields est un défaut.
        if r.get("pdf_mismatches"):
            problems.append(f"{form} : {r['pdf_mismatches']} champ(s) du PDF différent(s) de /fields")
        if base is None:
            continue
        if r["errors"] > base.get("errors", 0):
            problems.append(f"{form} : {r['errors']} champ(s) en erreur (référence {base.get('errors', 0)})")
        # Absentes d'une référence plus ancienne : pas de comparaison possible.
        # Information antérieure à la date de début reprise : aucune tolérance.
        if "anterior_found" in base and r.get("anterior_found", 0) > base["anterior_found"]:
            problems.append(f"{form} : {r['anterior_found']} champ(s) reprennent une information antérieure "
                            f"à la date de début (référence {base['anterior_found']})")
        if "invented" in base and r.get("invented", 0) > base["invented"] + max_field_drop:
            problems.append(f"{form} : {r['invented']} valeur(s) inventée(s) (référence {base['invented']})")
        # Une non-réponse écrite part dans le PDF : aucune tolérance.
        if "non_answers" in base and r.get("non_answers", 0) > base["non_answers"]:
            problems.append(f"{form} : {r['non_answers']} non-réponse(s) écrite(s) "
                            f"(référence {base['non_answers']})")

    # Précision globale, sur les seuls formulaires présents des deux côtés.
    shared = [r for r in results if r["status"] == "completed" and r["form"] in reference]
    if shared:
        cur = sum(r["correct"] for r in shared) / max(1, sum(r["truth_fields"] for r in shared))
        ref = (sum(reference[r["form"]]["correct"] for r in shared)
               / max(1, sum(reference[r["form"]]["truth_fields"] for r in shared)))
        if cur < ref - max_global_drop:
            problems.append(f"précision globale {cur:.1%} (référence {ref:.1%})")
    if min_accuracy is not None:
        overall = summarize(results)["accuracy"]
        if overall is not None and overall < min_accuracy:
            problems.append(f"précision globale {overall:.1%} sous le plancher {min_accuracy:.0%}")
    return problems


def baseline_from(results: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "_meta": {**meta, "updated": datetime.now(timezone.utc).isoformat(timespec="seconds")},
        "global": summarize(results),
        "forms": {r["form"]: {k: r[k] for k in ("correct", "truth_fields", "accuracy", "fill_rate", "errors",
                                                "non_answers", "non_answers_erased", "absent_fields", "invented",
                                                "anterior_found") if k in r}
                  for r in results if r["status"] == "completed"},
    }


def report_markdown(results: list[dict[str, Any]], problems: list[str],
                    baseline: dict[str, Any] | None) -> str:
    """Rapport lisible dans le journal ou les artefacts d'un job de CI, ou en commentaire de MR."""
    reference = (baseline or {}).get("forms", {})
    summary = summarize(results)
    lines = ["## Non-régression de l'extraction", ""]
    if summary["accuracy"] is not None:
        lines.append(f"**Précision globale : {summary['accuracy']:.1%}** "
                     f"({summary['correct']}/{summary['truth_fields']} champs, "
                     f"{summary['completed']}/{summary['forms']} dossiers traités, "
                     f"{summary['errors']} champ(s) en erreur)")
        lines.append("")
        lines.append(f"Valeurs inventées : **{summary['invented']}** sur {summary['absent_fields']} champs "
                     f"que les dossiers laissent vides · Non-réponses : **{summary['non_answers']}** écrites, "
                     f"{summary['non_answers_erased']} effacées par la normalisation · "
                     f"{summary['filled']} champs remplis")
        lines.append("")
        lines.append(f"PDF livré : **{summary['pdf_mismatches']}** champ(s) différent(s) de /fields "
                     f"({summary['pdf_checked']}/{summary['completed']} dossiers vérifiés)")
        cases = [r for r in results if r["status"] == "completed" and "piece_dates_total" in r]
        if any(r.get("anterior_found") for r in results if r["status"] == "completed") or cases:
            lines.append("")
            lines.append(f"Information antérieure à la date de début retrouvée dans le formulaire : "
                         f"**{summary['anterior_found']}** champ(s)")
        for r in cases:
            lines.append(f"Tri par date, {r['form']} : dates des pièces **{r['piece_dates_correct']}/"
                         f"{r['piece_dates_total']}** justes, {r['pieces_retained']}/{r['pieces']} pièces "
                         f"pré-retenues")
    lines.append("")
    lines.append("✅ Aucune régression." if not problems else "❌ **Régressions :**")
    lines += [f"- {p}" for p in problems]
    lines += ["", "| Dossier | Justes | Δ réf. | Remplis | Inventés | Non-réponses (effacées) | PDF | Erreurs | Durée |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        if r["status"] != "completed":
            lines.append(f"| {r['form']} | — | — | — | — | — | — | {r['status']} | — |")
            continue
        pdf = "—" if r.get("pdf_mismatches") is None else ("✓" if not r["pdf_mismatches"] else r["pdf_mismatches"])
        base = reference.get(r["form"])
        delta = f"{r['correct'] - base['correct']:+d}" if base else "n/a"
        lines.append(f"| {r['form']} | {r['correct']}/{r['truth_fields']} | {delta} | "
                     f"{r['filled']}/{r['fields']} | {r['invented']}/{r['absent_fields']} | "
                     f"{r['non_answers']} ({r['non_answers_erased']}) | {pdf} | {r['errors']} | "
                     f"{r.get('seconds', 0):.0f} s |")
    wrong = [(r["form"], d) for r in results if r["status"] == "completed"
             for d in r["details"] if not d["match"]]
    if wrong:
        lines += ["", "<details><summary>Champs faux ou manquants</summary>", "",
                  "| Formulaire | Champ | Attendu | Obtenu |", "|---|---|---|---|"]
        for form, d in wrong:
            got = d["extracted"].replace("\n", " ").replace("|", "/")[:60] or "∅"
            lines.append(f"| {form} | {d['id']} ({d['category']}) | {d['expected']} | {got} |")
        lines += ["", "</details>"]
    flagged = [(r["form"], d, "inventée") for r in results if r["status"] == "completed"
               for d in r.get("invented_details", [])]
    flagged += [(r["form"], d, "non-réponse") for r in results if r["status"] == "completed"
                for d in r.get("non_answer_details", [])]
    if flagged:
        lines += ["", "<details><summary>Valeurs inventées et non-réponses écrites</summary>", "",
                  "| Formulaire | Champ | Valeur | Défaut |", "|---|---|---|---|"]
        for form, d, kind in flagged:
            got = d["extracted"].replace("\n", " ").replace("|", "/")[:60]
            lines.append(f"| {form} | {d['id']} | {got} | {kind} |")
        lines += ["", "</details>"]
    anterior = [(r["form"], d) for r in results if r["status"] == "completed" for d in r.get("anterior_details", [])]
    if anterior:
        lines += ["", "<details><summary>Information antérieure à la date de début</summary>", "",
                  "| Dossier | Champ | Valeur | Fragment ancien |", "|---|---|---|---|"]
        for form, d in anterior:
            got = d["extracted"].replace("\n", " ").replace("|", "/")[:60]
            lines.append(f"| {form} | {d['id']} | {got} | {d['markers']} |")
        lines += ["", "</details>"]
    dates_wrong = [(r["form"], d) for r in results if r["status"] == "completed"
                   for d in r.get("piece_date_details", [])]
    if dates_wrong:
        lines += ["", "<details><summary>Dates de pièces fausses ou non trouvées dans le texte</summary>", "",
                  "| Dossier | Pièce | Attendue | Fiche | Trouvée dans le texte |", "|---|---|---|---|---|"]
        for form, d in dates_wrong:
            lines.append(f"| {form} | {d['piece']} | {d['expected']} | {d['extracted']} | "
                         f"{'oui' if d['found'] else 'non'} |")
        lines += ["", "</details>"]
    pdf_wrong = [(r["form"], d) for r in results if r["status"] == "completed" for d in r.get("pdf_details", [])]
    if pdf_wrong:
        lines += ["", "<details><summary>PDF différent de /fields</summary>", "",
                  "| Dossier | Champ | /fields | PDF |", "|---|---|---|---|"]
        for form, d in pdf_wrong:
            shown = d["fields"].replace("\n", " ").replace("|", "/")[:40] or "∅"
            written = d["pdf"].replace("\n", " ").replace("|", "/")[:60] or "∅"
            lines.append(f"| {form} | {d['id']} ({d['category']}) | {shown} | {written} |")
        lines += ["", "</details>"]
    timed = [r for r in results if r["status"] == "completed" and r.get("timings")]
    if timed:
        # « Attente » : ce que la durée vécue ajoute au pipeline (envoi, file d'attente,
        # sondage de /status). Une durée anormale se lit ici, étape par étape.
        lines += ["", "<details><summary>Durées par étape</summary>", "",
                  "| Dossier | Total | OCR et embeddings | Synthèse | Extraction | Remplissage | Attente |",
                  "|---|---|---|---|---|---|---|"]
        for r in timed:
            t = r["timings"]
            cells = [f"{t[k]:.0f} s" if k in t else "—"
                     for k in ("ocr_embed_pipeline", "medical_synthesis", "rag_extraction", "xfa_injection")]
            wait = f"{r['seconds'] - t['total']:.0f} s" if "total" in t else "—"
            lines.append(f"| {r['form']} | {r['seconds']:.0f} s | {' | '.join(cells)} | {wait} |")
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    """Point d'entrée. `client` permet aux tests de viser l'application en mémoire."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://localhost:8080")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--forms", nargs="*",
                        help="Dossiers ou formulaires (avec leurs variantes) à évaluer (défaut : tous)")
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    parser.add_argument("--update-baseline", action="store_true", help="Écrire le résultat comme nouvelle référence")
    parser.add_argument("--max-field-drop", type=int, default=MAX_FIELD_DROP)
    parser.add_argument("--max-global-drop", type=float, default=MAX_GLOBAL_DROP)
    parser.add_argument("--min-accuracy", type=float, help="Plancher absolu de précision globale (0-1)")
    parser.add_argument("--parallel", type=int, default=2, help="Dossiers soumis de front")
    parser.add_argument("--report", type=Path, help="Rapport markdown")
    parser.add_argument("--json", type=Path, help="Résultats détaillés")
    args = parser.parse_args(argv)

    forms = [d for d in sorted(load_scenarios())
             if not args.forms or d in args.forms or form_of(d) in args.forms]
    client = client or httpx.Client(base_url=args.api, headers={"X-API-Key": args.api_key}, timeout=900.0)
    try:
        health = client.get("/health").json()
    except httpx.HTTPError as exc:
        print(f"API injoignable ({args.api}) : {exc}", file=sys.stderr)
        return 2
    print(f"Backend {health.get('build')} — modèle {health.get('model')} — {len(forms)} dossiers")

    def _one(form: str) -> dict[str, Any]:
        result = run_form(client, form, dossier_pdfs(form))
        shown = (f"{result['correct']}/{result['truth_fields']}" if result["status"] == "completed"
                 else result["status"])
        print(f"  {form:40} {shown}")
        return result

    # Les dossiers du tri par date passent aussi par /cases, si le backend l'a activé.
    scenarios = load_scenarios()
    cases = [d for d in forms if scenarios[d].famille] if health.get("cases") else []

    def _one_case(dossier: str) -> dict[str, Any]:
        result = run_case(client, dossier, dossier_pdfs(dossier))
        shown = (f"{result['correct']}/{result['truth_fields']}" if result["status"] == "completed"
                 else result["status"])
        print(f"  {result['form']:40} {shown}")
        return result

    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        results = list(pool.map(_one, forms)) + list(pool.map(_one_case, cases))

    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline.exists() else None
    problems = compare(results, baseline, args.max_field_drop, args.max_global_drop, args.min_accuracy)
    report = report_markdown(results, problems, baseline)
    print("\n" + report)
    if args.report:
        args.report.write_text(report, encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    failed = [r for r in results if r["status"] != "completed"]
    if args.update_baseline:
        if failed:
            print("Référence non écrite : des dossiers n'ont pas été traités.", file=sys.stderr)
            return 2
        meta = {"build": health.get("build"), "model": health.get("model")}
        args.baseline.write_text(json.dumps(baseline_from(results, meta), ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
        print(f"Référence écrite : {args.baseline}")
        return 0
    if baseline is None:
        print("Aucune référence : lancer une fois avec --update-baseline sur main.", file=sys.stderr)
    if failed:
        return 2
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
