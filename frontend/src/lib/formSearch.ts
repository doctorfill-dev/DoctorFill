/**
 * Recherche d'un formulaire par son nom : quelques lettres suffisent.
 *
 * Insensible à la casse et aux accents (« epaule » trouve « Épaule »). Chaque
 * mot tapé doit se retrouver quelque part dans le titre, la catégorie ou
 * l'identifiant : « lca diab » trouve le questionnaire diabète de la Mobilière.
 */

/** Un formulaire tel que GET /forms le décrit (`details`). */
export interface FormInfo {
  id: string;
  title: string;
  category: string;
  /** Faux : formulaire ajouté sans dossier d'évaluation, à relire de près. */
  verified: boolean;
}

export function fold(text: string): string {
  return text.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

const SEPARATORS = /[^\p{L}\p{N}]+/u;

/** Mots d'un texte, sans accents ni majuscules ; « AI_MoyensAuxiliaires » donne aussi « moyens », « auxiliaires ». */
function words(text: string): string[] {
  const split = text.replace(/([a-z])([A-Z])/g, "$1 $2");
  return fold(split).split(SEPARATORS).filter(Boolean);
}

/**
 * Formulaires dont chaque mot tapé commence un mot du titre, de la catégorie
 * ou de l'identifiant : « ai » trouve « AI » sans trouver « questionnaire ».
 */
export function searchForms(forms: FormInfo[], query: string): FormInfo[] {
  const typed = words(query);
  if (typed.length === 0) return forms;
  return forms.filter((form) => {
    const known = words(`${form.title} ${form.category} ${form.id}`);
    return typed.every((word) => known.some((k) => k.startsWith(word)));
  });
}

/** Réponse de GET /forms, y compris celle d'un backend d'avant les titres (identifiants seuls). */
export function formsFromResponse(data: { forms?: string[]; details?: FormInfo[] }): FormInfo[] {
  const forms = Array.isArray(data.details)
    ? [...data.details]
    : (data.forms ?? []).map((id) => ({ id, title: id, category: "", verified: true }));
  // Dans l'ordre du titre affiché, pas de l'identifiant.
  return forms.sort((a, b) => a.title.localeCompare(b.title, "fr") || a.category.localeCompare(b.category, "fr"));
}
