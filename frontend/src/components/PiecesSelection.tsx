import { useState } from "react";
import { AlertTriangle, ChevronRight, FileText, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { CasePieces, Groupe, Piece, TYPE_LABELS, dateLabel, familleLabel, quoteExcerpt } from "@/lib/cases";

interface PiecesSelectionProps {
  data: CasePieces;
  onSubmit: (ids: string[]) => void;
  submitting: boolean;
}

const GROUPES: { id: Groupe; titre: string; aide: string }[] = [
  { id: "retenue", titre: "Retenues", aide: "Cochées d'office." },
  { id: "a_decider", titre: "À décider", aide: "Pas cochées : à vous de voir." },
  { id: "ecartee", titre: "Écartées", aide: "Pas cochées. Vous pouvez en reprendre une." },
];

function PieceRow({ piece, checked, onToggle }: { piece: Piece; checked: boolean; onToggle: () => void }) {
  const sansDate = piece.lisible && !piece.date_trouvee;
  return (
    <label
      className={`flex items-start gap-3 px-4 py-3 border-b border-zinc-100 last:border-b-0 ${
        piece.lisible ? "cursor-pointer hover:bg-zinc-50/60" : "opacity-60"
      }`}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={!piece.lisible}
        onChange={onToggle}
        className="mt-0.5 h-4 w-4 accent-emerald-600 shrink-0"
      />
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2 flex-wrap">
          <FileText className="w-3.5 h-3.5 text-zinc-400 shrink-0" />
          <span className="text-sm font-medium text-zinc-800 truncate">{piece.filename}</span>
          <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500 border border-zinc-200 rounded-sm px-1.5 py-0.5">
            {TYPE_LABELS[piece.type] ?? piece.type}
          </span>
        </div>
        <p className="text-xs text-zinc-600 mt-1">
          {piece.lisible && piece.date_trouvee ? (
            <span className="text-zinc-800">{dateLabel(piece.date_document, true)}</span>
          ) : sansDate ? (
            <span className="inline-flex items-center gap-1 text-amber-700 font-medium">
              <AlertTriangle className="w-3 h-3" />
              {dateLabel(piece.date_document, false)}
            </span>
          ) : null}
          {piece.auteur && <span className="text-zinc-400"> · {piece.auteur}</span>}
        </p>
        {piece.lisible && quoteExcerpt(piece.source_date) && (
          <p className="text-[11px] text-zinc-500 italic mt-0.5">{quoteExcerpt(piece.source_date)}</p>
        )}
        {piece.resume && <p className="text-xs text-zinc-500 mt-0.5">{piece.resume}</p>}
        <p className="text-[11px] text-zinc-400 mt-0.5">{piece.raison.texte}</p>
      </div>
    </label>
  );
}

/**
 * Écran « Pièces du dossier » : l'outil propose, le médecin décide.
 *
 * Trois groupes selon la proposition ; chaque case reste modifiable, sauf pour
 * une pièce illisible. Seules les pièces cochées servent au remplissage.
 */
export function PiecesSelection({ data, onSubmit, submitting }: PiecesSelectionProps) {
  const [checked, setChecked] = useState<Set<string>>(
    () => new Set(data.pieces.filter((p) => p.retenue).map((p) => p.id)),
  );
  const toggle = (id: string) =>
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const sansDate = data.pieces.filter((p) => p.lisible && !p.date_trouvee).length;
  const periode = data.date_debut ? ` · début le ${data.date_debut}` : "";

  return (
    <div className="h-full flex flex-col">
      <div className="px-4 py-3 border-b border-zinc-200 bg-zinc-50/50">
        <p className="text-sm font-semibold text-zinc-800">Pièces du dossier</p>
        <p className="text-xs text-zinc-500">
          {familleLabel(data.famille)}{periode} · {checked.size} pièce(s) cochée(s) sur {data.pieces.length}
        </p>
      </div>

      {sansDate > 0 && (
        <div role="status" className="mx-4 mt-3 flex items-start gap-2 text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-sm px-3 py-2">
          <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
          <span>
            {sansDate} pièce(s) sans date trouvée. Vérifiez-les et décidez vous-même.
          </span>
        </div>
      )}

      <div className="flex-1 overflow-y-auto custom-scrollbar p-4 space-y-4">
        {GROUPES.map((g) => {
          const pieces = data.pieces.filter((p) => p.groupe === g.id);
          if (pieces.length === 0) return null;
          return (
            <section key={g.id} className="border border-zinc-200 rounded-sm bg-white">
              <header className="px-4 py-2 border-b border-zinc-100 bg-zinc-50 flex items-baseline justify-between">
                <span className="text-xs font-mono font-semibold text-zinc-600 uppercase tracking-wider">
                  {g.titre} ({pieces.length})
                </span>
                <span className="text-[11px] text-zinc-400">{g.aide}</span>
              </header>
              {pieces.map((p) => (
                <PieceRow key={p.id} piece={p} checked={checked.has(p.id)} onToggle={() => toggle(p.id)} />
              ))}
            </section>
          );
        })}
      </div>

      <div className="border-t border-zinc-200 p-4">
        <Button
          onClick={() => onSubmit(data.pieces.filter((p) => checked.has(p.id)).map((p) => p.id))}
          disabled={submitting || checked.size === 0}
          className="w-full bg-zinc-900 hover:bg-zinc-800 text-white font-medium rounded-sm h-11 text-sm disabled:opacity-50"
        >
          {submitting ? (
            <span className="flex items-center"><Loader2 className="mr-2 h-4 w-4 animate-spin" /> Envoi...</span>
          ) : (
            <span className="flex items-center">Remplir avec ces pièces <ChevronRight className="ml-2 h-4 w-4" /></span>
          )}
        </Button>
        {checked.size === 0 && (
          <p className="text-[11px] text-zinc-400 text-center mt-2">Cochez au moins une pièce.</p>
        )}
      </div>
    </div>
  );
}
