/**
 * Fichiers déposés : ajout à la liste sans doublon.
 *
 * Un même fichier déposé deux fois n'apparaît qu'une fois. Deux fichiers de
 * même nom venus de dossiers différents (« a/rapport.pdf », « b/rapport.pdf »)
 * sont gardés tous les deux : la clé est le nom et la taille, pas le nom seul.
 */
export interface DroppedFile {
  name: string;
  size: number;
}

const key = (f: DroppedFile) => `${f.name}\u0000${f.size}`;

export function mergeReports<T extends DroppedFile>(previous: T[], added: T[]): T[] {
  const seen = new Set<string>();
  return [...previous, ...added].filter((f) => {
    const k = key(f);
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}
