import { FAMILLES, Famille, OLDEST_START_DATE, needsStartDate } from "@/lib/cases";

interface CaseOptionsProps {
  famille: Famille | null;
  onFamille: (famille: Famille) => void;
  /** Date de début, au format du champ date (AAAA-MM-JJ). */
  dateDebut: string;
  onDateDebut: (value: string) => void;
  /** Dernier jour accepté (AAAA-MM-JJ) : aujourd'hui. */
  maxDate?: string;
  disabled?: boolean;
}

/**
 * Parcours « selon la date » : la famille d'assurance, puis la date de début.
 *
 * La date est masquée pour l'invalidité, qui porte sur tout le dossier.
 */
export function CaseOptions({ famille, onFamille, dateDebut, onDateDebut, maxDate, disabled = false }: CaseOptionsProps) {
  return (
    <div className="flex flex-col gap-3">
      <div>
        <p className="text-xs font-semibold text-zinc-700 mb-1.5">Assurance</p>
        <div role="radiogroup" aria-label="Famille d'assurance" className="grid grid-cols-2 gap-2">
          {FAMILLES.map((f) => (
            <button
              key={f.id}
              type="button"
              role="radio"
              aria-checked={famille === f.id}
              disabled={disabled}
              onClick={() => onFamille(f.id)}
              className={`h-9 rounded-sm border text-sm font-medium transition-colors disabled:opacity-50 ${
                famille === f.id
                  ? "border-emerald-500 bg-emerald-50 text-emerald-800"
                  : "border-zinc-200 bg-white text-zinc-600 hover:border-zinc-300"
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {needsStartDate(famille) && (
        <label className="flex flex-col gap-1.5">
          <span className="text-xs font-semibold text-zinc-700">
            Début de {famille === "accident" ? "l'accident" : famille === "maladie" ? "la maladie" : "l'incapacité"}
          </span>
          <input
            type="date"
            value={dateDebut}
            min={OLDEST_START_DATE}
            max={maxDate}
            disabled={disabled}
            onChange={(e) => onDateDebut(e.target.value)}
            className="h-9 px-3 text-sm rounded-sm border border-zinc-300 bg-white outline-none focus:ring-1 focus:ring-emerald-500 disabled:opacity-50"
          />
          <span className="text-[11px] text-zinc-400">
            Les pièces datées avant ce jour ne sont pas cochées d'office.
          </span>
        </label>
      )}
      {famille === "invalidite" && (
        <p className="text-[11px] text-zinc-400">Invalidité : tout le dossier est retenu d'office.</p>
      )}
    </div>
  );
}
