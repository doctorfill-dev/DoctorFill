import { useId, useMemo, useRef, useState, KeyboardEvent } from "react";
import { Search, X } from "lucide-react";
import { FormInfo, searchForms } from "@/lib/formSearch";

interface FormPickerProps {
  forms: FormInfo[];
  value: string;
  onChange: (formId: string) => void;
  /** Vrai tant que la liste n'est pas arrivée de l'API. */
  loading?: boolean;
}

/**
 * Choix du formulaire : on tape quelques lettres, la liste se filtre, on choisit.
 *
 * Clavier : ↑ ↓ pour parcourir, Entrée pour choisir, Échap pour fermer.
 * Combobox ARIA (liste de suggestions) : lisible par un lecteur d'écran.
 */
export function FormPicker({ forms, value, onChange, loading = false }: FormPickerProps) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const listId = useId();

  const selected = forms.find((f) => f.id === value);
  const results = useMemo(() => searchForms(forms, query), [forms, query]);

  const choose = (form: FormInfo) => {
    onChange(form.id);
    setQuery("");
    setOpen(false);
    inputRef.current?.blur();
  };

  const moveTo = (index: number) => {
    setActive(index);
    listRef.current?.children[index]?.scrollIntoView({ block: "nearest" });
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!open) { setOpen(true); return; }
      moveTo(Math.max(0, Math.min(active + 1, results.length - 1)));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      moveTo(Math.max(active - 1, 0));
    } else if (e.key === "Enter") {
      if (open && results[active]) {
        e.preventDefault();
        choose(results[active]);
      }
    } else if (e.key === "Escape") {
      setOpen(false);
      setQuery("");
    }
  };

  const placeholder = loading
    ? "Connexion API..."
    : selected
      // Des titres se répètent (« Admission », « Rapport médical intermédiaire ») :
      // la catégorie les distingue.
      ? selected.category ? `${selected.title} (${selected.category.split(" ; ")[0]})` : selected.title
      : `Chercher parmi ${forms.length} formulaires…`;

  return (
    <div className="relative w-full sm:w-96">
      <div className="flex items-center h-9 rounded-sm border border-zinc-300 bg-white px-2.5 focus-within:ring-1 focus-within:ring-emerald-500 transition-all">
        <Search className="w-3.5 h-3.5 text-zinc-400 shrink-0" aria-hidden="true" />
        <input
          ref={inputRef}
          type="text"
          role="combobox"
          aria-label="Formulaire à remplir"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && results[active] ? `${listId}-${active}` : undefined}
          disabled={loading}
          value={query}
          placeholder={placeholder}
          title={selected ? `${selected.title} — ${selected.category}` : undefined}
          onFocus={() => { setOpen(true); setActive(0); }}
          onBlur={() => { setOpen(false); setQuery(""); }}
          onChange={(e) => { setQuery(e.target.value); setOpen(true); setActive(0); }}
          onKeyDown={onKeyDown}
          className={`flex-1 min-w-0 bg-transparent px-2 text-sm outline-none ${selected && !query ? "placeholder:text-zinc-900 placeholder:font-medium" : "placeholder:text-zinc-400"}`}
        />
        {query && (
          <button
            type="button"
            aria-label="Effacer la recherche"
            onMouseDown={(e) => { e.preventDefault(); setQuery(""); setActive(0); }}
            className="text-zinc-400 hover:text-zinc-700"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        )}
      </div>

      {open && !loading && results.length === 0 && (
        <p className="absolute right-0 z-20 mt-1 w-full rounded-sm border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-500">
          Aucun formulaire ne correspond à « {query} ».
        </p>
      )}
      {open && !loading && results.length > 0 && (
        <ul
          ref={listRef}
          id={listId}
          role="listbox"
          aria-label="Formulaires"
          // Sans cela, un clic sur la barre de défilement retire le focus du
          // champ, et la liste se ferme avant qu'on ait pu la faire défiler.
          onMouseDown={(e) => e.preventDefault()}
          className="absolute right-0 z-20 mt-1 max-h-96 w-full overflow-y-auto rounded-sm border border-zinc-300 bg-white py-1 text-sm"
        >
          {results.map((form, index) => (
            <li
              key={form.id}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === active}
              // mousedown : le clic arrive avant que le champ ne perde le focus.
              onMouseDown={(e) => { e.preventDefault(); choose(form); }}
              onMouseEnter={() => setActive(index)}
              className={`cursor-pointer px-3 py-1.5 border-l-2 ${index === active ? "bg-emerald-50 border-emerald-500" : "border-transparent"} ${form.id === value ? "font-semibold" : ""}`}
            >
              <div className="flex items-center gap-2">
                <span className="text-zinc-900">{form.title}</span>
                {!form.verified && (
                  <span
                    className="shrink-0 rounded-sm border border-amber-300 bg-amber-50 px-1 text-[10px] font-mono uppercase tracking-wider text-amber-700"
                    title="Formulaire ajouté récemment : relisez chaque champ avant envoi."
                  >
                    nouveau
                  </span>
                )}
              </div>
              {form.category && <div className="text-xs text-zinc-500 truncate">{form.category}</div>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
