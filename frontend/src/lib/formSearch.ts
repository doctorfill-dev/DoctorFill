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

/** Formulaires dont chaque mot de `query` apparaît dans le titre, la catégorie ou l'identifiant. */
export function searchForms(forms: FormInfo[], query: string): FormInfo[] {
  const words = fold(query).split(/[\s,;/_-]+/).filter(Boolean);
  if (words.length === 0) return forms;
  return forms.filter((form) => {
    const haystack = fold(`${form.title} ${form.category} ${form.id.replace(/_/g, " ")}`);
    return words.every((word) => haystack.includes(word));
  });
}

/** Réponse de GET /forms, y compris celle d'un backend d'avant les titres (identifiants seuls). */
export function formsFromResponse(data: { forms?: string[]; details?: FormInfo[] }): FormInfo[] {
  if (Array.isArray(data.details)) return data.details;
  return (data.forms ?? []).map((id) => ({ id, title: id, category: "", verified: true }));
}
