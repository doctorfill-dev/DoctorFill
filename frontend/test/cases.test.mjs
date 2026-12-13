// Tests of the pure helpers of the date-sorting flow (src/lib/cases.ts,
// src/lib/files.ts). `npm run test:functions` compiles them into .lib-test/.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  CASES_UNAVAILABLE,
  backendAfterHealth,
  caseOptionsError,
  dateLabel,
  inputsLocked,
  quoteExcerpt,
  sheetAsText,
  submitRoute,
  todayIso,
} from "../.lib-test/cases.js";
import { mergeReports } from "../.lib-test/files.js";

test("« Selon la date » never falls back to /process-form", () => {
  assert.deepEqual(submitRoute("date", true), { route: "cases" });
  for (const state of [false, undefined]) {
    assert.deepEqual(submitRoute("date", state), { error: CASES_UNAVAILABLE });
  }
  assert.deepEqual(submitRoute("dossier", true), { route: "process-form" });
  assert.deepEqual(submitRoute("dossier", undefined), { route: "process-form" });
});

test("an isolated /health failure keeps the last known backend", () => {
  const known = { version: "1.2.3", cases: true };
  assert.equal(backendAfterHealth(known, { ok: false }), known);
  assert.equal(backendAfterHealth(null, { ok: false }), null);
  const fresh = { version: "1.2.4", cases: false };
  assert.equal(backendAfterHealth(known, { ok: true, data: fresh }), fresh);
  // Answer without the key: no version, the state is unknown.
  assert.equal(backendAfterHealth(known, { ok: true, data: { status: "ok" } }), null);
});

test("a start date in the future is refused, today is accepted", () => {
  const today = todayIso(new Date(2026, 2, 5, 23, 59));
  assert.equal(today, "2026-03-05");
  assert.equal(caseOptionsError("maladie", "2026-03-06", today), "La date de début est dans le futur.");
  assert.equal(caseOptionsError("accident", "2026-03-05", today), null);
  assert.equal(caseOptionsError("perte_de_gain", "", today), "Indiquez la date de début.");
  assert.match(caseOptionsError(null, "2026-03-01", today), /assurance/);
  assert.equal(caseOptionsError("invalidite", "", today), null);
  assert.match(caseOptionsError("maladie", "0001-01-01", today), /trop ancienne/);
  assert.match(caseOptionsError("maladie", "1899-12-31", today), /trop ancienne/);
  assert.equal(caseOptionsError("maladie", "1900-01-01", today), null);
});

test("dates are 'found in the text' or 'not found', never 'reliable'", () => {
  assert.equal(dateLabel("05.03.2026", true), "05.03.2026 (date trouvée dans le texte)");
  assert.equal(dateLabel("05.03.2026", false), "date non trouvée");
  assert.equal(dateLabel(null, false), "date non trouvée");
  const sheet = sheetAsText({
    famille: "maladie", date_debut: "01.03.2026", formulaire: "Form_X", choisi_le: "05.03.2026 10:00",
    pieces: [
      { nom: "a.pdf", date: "05.03.2026", date_trouvee: true, type: "consultation", retenue: true,
        raison: "datée à partir de la date de début", choix: "règle" },
      { nom: "b.pdf", date: null, date_trouvee: false, type: "autre", retenue: false,
        raison: "sans date : au choix du médecin", choix: "règle" },
    ],
  });
  assert.match(sheet, /a\.pdf — 05\.03\.2026 \(date trouvée dans le texte\)/);
  assert.match(sheet, /b\.pdf — date non trouvée/);
  assert.doesNotMatch(sheet, /fiable|sûre/i);
});

test("the excerpt carrying the date is quoted and cut cleanly", () => {
  assert.equal(quoteExcerpt("Lausanne,  le 05.03.2026"), "« Lausanne, le 05.03.2026 »");
  assert.equal(quoteExcerpt(""), "");
  assert.equal(quoteExcerpt(null), "");
  const long = quoteExcerpt("Compte rendu de la consultation du 05.03.2026 au service de rhumatologie de l'hôpital cantonal");
  assert.ok(long.startsWith("« Compte rendu") && long.endsWith("… »"), long);
  assert.ok(long.length <= 90 + 4, long);
  assert.doesNotMatch(long, /\s… »$/);
});

test("the drop zone and options are locked while pieces await the doctor's choice", () => {
  assert.equal(inputsLocked({ isLoading: false, awaitingSelection: true }), true);
  assert.equal(inputsLocked({ isLoading: true, awaitingSelection: false }), true);
  assert.equal(inputsLocked({ isLoading: false, awaitingSelection: false }), false);
});

test("two files with the same name from different folders are both kept", () => {
  const a = { name: "rapport.pdf", size: 1200 };
  const b = { name: "rapport.pdf", size: 3400 };
  assert.deepEqual(mergeReports([a], [b]), [a, b]);
  assert.deepEqual(mergeReports([a, b], [{ ...a }]), [a, b]);           // same file dropped again
  const zipped = [{ name: "a/rapport.pdf", size: 10 }, { name: "b/rapport.pdf", size: 10 }];
  assert.deepEqual(mergeReports([], zipped), zipped);
});
