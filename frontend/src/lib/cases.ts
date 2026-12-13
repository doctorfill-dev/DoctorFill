/**
 * Parcours « selon la date » : types et textes des routes /cases de l'API
 * (docs/wiki/Tri-par-date.md).
 *
 * Le médecin choisit la famille d'assurance et la date de début ; l'API lit les
 * pièces, dresse une fiche par pièce et propose un tri ; le médecin ajuste,
 * puis le formulaire est rempli avec les seules pièces retenues.
 */

export type Famille = "maladie" | "accident" | "perte_de_gain" | "invalidite";

export const FAMILLES: { id: Famille; label: string }[] = [
  { id: "maladie", label: "Maladie" },
  { id: "accident", label: "Accident" },
  { id: "perte_de_gain", label: "Perte de gain" },
  { id: "invalidite", label: "Invalidité" },
];

/** L'invalidité porte sur tout le dossier : pas de date de début. */
export const needsStartDate = (famille: Famille | null) => famille !== null && famille !== "invalidite";

export type Groupe = "retenue" | "a_decider" | "ecartee";

/** Une pièce telle que GET /cases/{id}/pieces la décrit. Jamais son texte. */
export interface Piece {
  id: string;
  filename: string;
  /** Faux : l'OCR n'a rien pu lire ; la pièce ne peut pas être retenue. */
  lisible: boolean;
  /** Faux : le modèle n'a pas pu dresser la fiche. */
  fiche_lue: boolean;
  date_document: string | null;
  /**
   * Vrai si la date rendue figure dans le texte de la pièce, avec l'extrait
   * qui la porte, et n'est pas une date de naissance. Ne garantit pas que ce
   * soit la date de rédaction (un antécédent, un rendez-vous peuvent passer).
   */
  date_trouvee: boolean;
  /** Date la plus récente du texte, hors naissance, lue sans modèle. */
  date_max_texte: string | null;
  type: string;
  auteur: string | null;
  resume: string | null;
  source_date: string | null;
  groupe: Groupe;
  raison: { code: string; texte: string };
  retenue: boolean;
  retenue_proposee: boolean;
  origine: "regle" | "medecin";
}

export interface CasePieces {
  famille: Famille;
  date_debut: string | null;
  form_id: string;
  selection_faite: boolean;
  pieces: Piece[];
}

/** Réponse de GET /cases/{id}/selection : la fiche de sélection. */
export interface SelectionSheet {
  famille: Famille;
  date_debut: string | null;
  formulaire: string;
  choisi_le: string;
  pieces: {
    nom: string;
    date: string | null;
    date_trouvee: boolean;
    type: string;
    retenue: boolean;
    raison: string;
    choix: "règle" | "médecin";
  }[];
}

export const TYPE_LABELS: Record<string, string> = {
  consultation: "Consultation",
  imagerie: "Imagerie",
  rapport_hospitalier: "Rapport hospitalier",
  urgences: "Urgences",
  operation: "Opération",
  hospitalisation: "Hospitalisation",
  certificat: "Certificat",
  laboratoire: "Laboratoire",
  lettre: "Lettre",
  autre: "Autre",
};

/** Date d'une pièce telle que le médecin la lit : trouvée dans le texte, ou non. */
export function dateLabel(date: string | null, trouvee: boolean): string {
  if (date && trouvee) return `${date} (date trouvée dans le texte)`;
  return "date non trouvée";
}

/** Extrait qui porte la date, entre guillemets français, coupé proprement s'il est long. */
export function quoteExcerpt(excerpt: string | null | undefined, max = 90): string {
  const text = (excerpt ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "";
  if (text.length <= max) return `« ${text} »`;
  const cut = text.slice(0, max);
  const space = cut.lastIndexOf(" ");
  return `« ${(space > max * 0.6 ? cut.slice(0, space) : cut).trimEnd()}… »`;
}

export const familleLabel = (famille: Famille) => FAMILLES.find((f) => f.id === famille)?.label ?? famille;

/** « 2026-03-01 » (champ date du navigateur) → « 01.03.2026 ». */
export function toSwissDate(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  return match ? `${match[3]}.${match[2]}.${match[1]}` : iso;
}

/** Fiche de sélection en texte simple, lisible sans outil. */
export function sheetAsText(sheet: SelectionSheet): string {
  const line = (p: SelectionSheet["pieces"][number]) => {
    const date = dateLabel(p.date, p.date_trouvee);
    return `- ${p.nom} — ${date} — ${TYPE_LABELS[p.type] ?? p.type} — ${p.raison} (choix : ${p.choix})`;
  };
  const kept = sheet.pieces.filter((p) => p.retenue);
  const left = sheet.pieces.filter((p) => !p.retenue);
  return [
    "Fiche de sélection",
    "",
    `Famille : ${familleLabel(sheet.famille)}`,
    `Date de début : ${sheet.date_debut ?? "sans objet"}`,
    `Formulaire : ${sheet.formulaire}`,
    `Choix fait le : ${sheet.choisi_le}`,
    "",
    `Pièces retenues (${kept.length}) :`,
    ...(kept.length ? kept.map(line) : ["- aucune"]),
    "",
    `Pièces non retenues (${left.length}) :`,
    ...(left.length ? left.map(line) : ["- aucune"]),
    "",
  ].join("\n");
}

export type Mode = "dossier" | "date";

export const CASES_UNAVAILABLE =
  "Le tri par date n'est pas disponible pour le moment (serveur injoignable ou parcours coupé). " +
  "Rien n'a été envoyé. Réessayez dans un instant, ou choisissez « Tout le dossier ».";

/**
 * Route d'envoi du dossier. Elle dépend du mode choisi par le médecin, jamais
 * de l'état du serveur : « Selon la date » n'envoie jamais tout le dossier à
 * /process-form, même si le dernier contrôle /health a échoué.
 */
export function submitRoute(
  mode: Mode,
  casesEnabled: boolean | undefined,
): { route: "cases" | "process-form" } | { error: string } {
  if (mode === "dossier") return { route: "process-form" };
  return casesEnabled === true ? { route: "cases" } : { error: CASES_UNAVAILABLE };
}

/**
 * État du backend après un contrôle /health. Un échec isolé (réseau, 5xx)
 * garde le dernier état connu ; une réponse sans version (pas de clé) le rend
 * inconnu.
 */
export function backendAfterHealth<T extends { version?: string }>(
  previous: T | null,
  check: { ok: true; data: T | null | undefined } | { ok: false },
): T | null {
  if (!check.ok) return previous;
  return check.data?.version ? check.data : null;
}

/** Aujourd'hui, au format du champ date (AAAA-MM-JJ), à l'heure de l'appareil. */
export function todayIso(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** Plus ancienne date de début acceptée (AAAA-MM-JJ), comme l'API. */
export const OLDEST_START_DATE = "1900-01-01";

/** Ce qui manque aux options du parcours « selon la date », ou null. */
export function caseOptionsError(famille: Famille | null, dateDebut: string, today: string): string | null {
  if (!famille) return "Choisissez l'assurance : maladie, accident, perte de gain ou invalidité.";
  if (!needsStartDate(famille)) return null;
  if (!dateDebut) return "Indiquez la date de début.";
  if (dateDebut > today) return "La date de début est dans le futur.";
  if (dateDebut < OLDEST_START_DATE) return "La date de début est trop ancienne (avant le 01.01.1900).";
  return null;
}

/**
 * Dépôt et options verrouillés : pendant un traitement, et tant que des pièces
 * attendent le choix du médecin (un second envoi créerait un autre cas).
 */
export function inputsLocked(state: { isLoading: boolean; awaitingSelection: boolean }): boolean {
  return state.isLoading || state.awaitingSelection;
}
