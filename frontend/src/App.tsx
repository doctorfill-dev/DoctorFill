import { useState, useEffect, useRef, DragEvent } from "react";
import ReactMarkdown from "react-markdown";
import JSZip from "jszip";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { PdfViewer } from "@/components/PdfViewer";
import { FormPicker } from "@/components/FormPicker";
import { CaseOptions } from "@/components/CaseOptions";
import { PiecesSelection } from "@/components/PiecesSelection";
import { FormInfo, formsFromResponse } from "@/lib/formSearch";
import {
  CasePieces, Famille, Mode, SelectionSheet, backendAfterHealth, caseOptionsError, inputsLocked, needsStartDate,
  sheetAsText, submitRoute, toSwissDate, todayIso,
} from "@/lib/cases";
import { mergeReports } from "@/lib/files";
import {
  Loader2, FolderArchive, FileCheck, FileText, Trash2,
  ChevronRight, Server, Send, Bot, User, ClipboardList, MessageSquare, Copy, Check,
  Brain, RefreshCw, Save, Wand2, AlertTriangle, Timer,
} from "lucide-react";

// Same origin by default: on Cloudflare Pages, /api/* is relayed to the API by
// functions/api/[[path]].ts, which adds the API key server side. The key is
// never part of this bundle. In local development, Vite proxies /api to the
// orchestrator (vite.config.ts); VITE_API_BASE_URL can point elsewhere.
const BASE_URL = import.meta.env.VITE_API_BASE_URL || "/api";

/** Réponse de GET /stats : repères de durée sur les exécutions abouties. */
interface PipelineStats {
  runs: number;
  average_seconds: number | null;
  recent_average_seconds: number | null;
  average_seconds_per_document: number | null;
  last_seconds: number | null;
}

/** Réponse de GET /health : identité du backend piloté par cette interface. */
interface BackendInfo {
  version: string;
  /** Identité complète, `version+commit.horodatage` (SemVer 2.0). */
  build?: string;
  commit?: string;
  built_at?: string;
  model: string;
  forms: number;
  /** Parcours « selon la date » activé côté API (CASES_ENABLED). */
  cases?: boolean;
}

/**
 * Disponibilité de l'API. `maintenance` : le Spark sert une autre charge et
 * répond 503 avec `{"status": "maintenance"}` ; `down` : rien ne répond.
 */
type ApiStatus = "unknown" | "ok" | "maintenance" | "down";

/** Identité de ce build de l'interface, figée par vite.config.ts. */
const UI_BUILD = {
  version: __APP_VERSION__,
  commit: __APP_COMMIT__,
  builtAt: __APP_BUILT_AT__,
};

// Erreur de statut définitive : inutile de réinterroger le serveur.
class PollFatalError extends Error {}

// Coupures tolérées pendant le suivi d'une tâche avant d'abandonner.
const MAX_POLL_FAILURES = 6;

const apiFetch = (url: string, options: RequestInit = {}) => fetch(url, options);

// Le jeton d'un job voyage dans l'en-tête X-Job-Token, jamais dans l'URL : une
// URL finit dans les journaux et l'historique (#32).
const jobFetch = (url: string, token: string, options: RequestInit = {}) => {
  const headers = new Headers(options.headers);
  headers.set("X-Job-Token", token);
  return fetch(url, { ...options, headers });
};

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

/**
 * Rattachement d'une valeur à son texte source, établi côté backend par
 * core/provenance. Du plus fort au plus faible : la valeur est citée mot pour
 * mot, elle figure ailleurs dans le dossier, elle est reformulée, ou la
 * citation ne se retrouve nulle part.
 */
type Grounding = "verified" | "attested" | "inferred" | "unverified" | "not_checkable";

interface FormField {
  id: string;
  label: string;
  question: string;
  section: string;
  value: string | null;
  source_quote: string | null;
  grounding: Grounding | null;
  source_document: string | null;
  source_page: number | null;
  source_excerpt: string | null;
  source_match: string | null;
}

const GROUNDING_UI: Record<Grounding, { label: string; className: string; title: string }> = {
  verified: {
    label: "vérifié",
    className: "bg-emerald-50 text-emerald-700 border-emerald-200",
    title: "La valeur est citée mot pour mot dans le passage ci-dessous.",
  },
  attested: {
    label: "attesté",
    className: "bg-emerald-50/60 text-emerald-600 border-emerald-100",
    title: "La valeur figure dans le dossier, mais pas à l'endroit cité par le modèle.",
  },
  inferred: {
    label: "reformulé",
    className: "bg-amber-50 text-amber-700 border-amber-200",
    title: "Le passage cité est réel, mais la valeur en est une reformulation : à relire.",
  },
  unverified: {
    label: "non tracé",
    className: "bg-red-50 text-red-700 border-red-200",
    title: "Le passage cité ne se retrouve dans aucun document : à vérifier impérativement.",
  },
  not_checkable: {
    label: "non vérifiable",
    className: "bg-zinc-50 text-zinc-500 border-zinc-200",
    title: "Valeur trop courte pour être recherchée dans le texte (M, F, un nombre isolé).",
  },
};

function GroundingBadge({ grounding }: { grounding: Grounding }) {
  const ui = GROUNDING_UI[grounding];
  return (
    <span
      title={ui.title}
      className={`shrink-0 px-1.5 py-0.5 rounded-sm border text-[9px] font-mono uppercase tracking-wider ${ui.className}`}
    >
      {ui.label}
    </span>
  );
}

/**
 * Passage source, avec le fragment exact surligné.
 *
 * On affiche le texte réel du dossier plutôt que la citation rendue par le
 * modèle : c'est ce qui transforme l'avertissement en vérification.
 */
function SourceEvidence({ field }: { field: FormField }) {
  if (!field.source_excerpt) {
    return field.source_quote ? (
      <p className="text-[11px] text-zinc-400 mt-1.5 italic line-clamp-2" title={field.source_quote}>
        « {field.source_quote} »
      </p>
    ) : null;
  }

  const match = field.source_match;
  const at = match ? field.source_excerpt.indexOf(match) : -1;
  const origin = [field.source_document, field.source_page ? `p. ${field.source_page}` : null]
    .filter(Boolean).join(" · ");

  return (
    <div className="mt-1.5">
      <p className="text-[11px] text-zinc-500 leading-snug" title={field.source_excerpt}>
        {at < 0 ? field.source_excerpt : (
          <>
            {field.source_excerpt.slice(0, at)}
            <mark className="bg-amber-100 text-zinc-800 rounded-sm px-0.5">{match}</mark>
            {field.source_excerpt.slice(at + (match?.length ?? 0))}
          </>
        )}
      </p>
      {origin && <p className="text-[10px] font-mono text-zinc-400 mt-0.5">{origin}</p>}
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = () => {
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };
  return (
    <button
      onClick={handleCopy}
      title="Copier la réponse"
      className="shrink-0 p-1.5 rounded-sm border border-zinc-200 hover:border-emerald-400 hover:text-emerald-600 text-zinc-400 transition-colors"
    >
      {copied ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
    </button>
  );
}

/**
 * Identité d'un déploiement : version affichée, commit au survol.
 *
 * Le commit est le seul discriminant entre deux builds d'une même version —
 * c'est lui qu'on cite pour reproduire un comportement observé en production.
 */
function BuildTag({
  label, version, commit, builtAt, detail, stale = false, staleDetail,
}: {
  label: string;
  version: string;
  commit?: string;
  builtAt?: string;
  detail: string;
  stale?: boolean;
  staleDetail?: string;
}) {
  const known = commit && commit !== "inconnu";
  const lines = [
    stale && staleDetail ? staleDetail : detail,
    known ? `commit ${commit}` : "commit inconnu — image construite hors du script de déploiement",
    builtAt && builtAt !== "inconnue" ? `build du ${builtAt}` : null,
  ].filter(Boolean);

  return (
    <span
      className={`text-xs font-mono tracking-wider ${stale ? "text-amber-600" : "text-zinc-500"}`}
      title={lines.join("\n")}
    >
      {label} v{version}
      {known && <span className="text-zinc-400">·{commit}</span>}
      {stale && " ⚠"}
    </span>
  );
}

/** mm:ss — au-delà de l'heure, hh:mm:ss. */
function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = total % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
}

/**
 * Chronomètre du traitement en cours, puis durée de la dernière exécution,
 * confrontés à la moyenne des exécutions abouties.
 *
 * La moyenne sert d'attente : elle dit au clinicien combien de temps il va
 * patienter, ce qu'une barre de progression seule ne dit pas.
 */
function DureeIndicateur({
  running, elapsed, lastDuration, stats,
}: {
  running: boolean;
  elapsed: number;
  lastDuration: number | null;
  stats: PipelineStats | null;
}) {
  const moyenne = stats?.recent_average_seconds ?? stats?.average_seconds ?? null;
  const repere = moyenne !== null && stats
    ? `moyenne ${formatDuration(moyenne)} sur ${stats.runs} exécution${stats.runs > 1 ? "s" : ""}`
    : "aucune moyenne disponible";

  if (running) {
    return (
      <div className="flex items-center justify-between gap-2 text-xs font-mono text-zinc-500 bg-zinc-50 border border-zinc-200 px-3 py-2 rounded-sm">
        <span className="flex items-center gap-2">
          <Timer className="w-3.5 h-3.5 text-emerald-600" />
          <span className="text-zinc-900 font-semibold tabular-nums">{formatDuration(elapsed)}</span>
        </span>
        <span className="text-zinc-400">{repere}</span>
      </div>
    );
  }

  if (lastDuration !== null) {
    return (
      <div className="flex items-center justify-between gap-2 text-xs font-mono text-zinc-500 bg-emerald-50/60 border border-emerald-100 px-3 py-2 rounded-sm">
        <span className="flex items-center gap-2">
          <Timer className="w-3.5 h-3.5 text-emerald-600" />
          <span className="text-emerald-800 font-semibold tabular-nums">
            terminé en {formatDuration(lastDuration)}
          </span>
        </span>
        <span className="text-zinc-400">{repere}</span>
      </div>
    );
  }

  if (!stats || stats.runs === 0) return null;
  return (
    <div className="flex items-center gap-2 text-xs font-mono text-zinc-400 px-3 py-2">
      <Timer className="w-3.5 h-3.5" />
      <span>
        {repere}
        {stats.average_seconds_per_document !== null &&
          ` · ${formatDuration(stats.average_seconds_per_document)} par document`}
      </span>
    </div>
  );
}

// Group fields by section number
function groupBySection(fields: FormField[]): Record<string, FormField[]> {
  return fields.reduce((acc, f) => {
    const s = f.section || "Autres";
    if (!acc[s]) acc[s] = [];
    acc[s].push(f);
    return acc;
  }, {} as Record<string, FormField[]>);
}

export default function App() {
  const [reports, setReports] = useState<File[]>([]);
  const [availableForms, setAvailableForms] = useState<FormInfo[]>([]);
  const [formId, setFormId] = useState<string>("");
  const [isLoading, setIsLoading] = useState(false);
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string>("");
  const [progress, setProgress] = useState<number>(0);
  /** Chronomètre : origine du traitement en cours, puis durée définitive. */
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState<number>(0);
  const [lastDuration, setLastDuration] = useState<number | null>(null);
  const [stats, setStats] = useState<PipelineStats | null>(null);

  // Chat state
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobToken, setJobToken] = useState<string>("");
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatLoading, setChatLoading] = useState(false);
  const [chatTab, setChatTab] = useState<"assistant" | "fields" | "context">("assistant");
  const chatEndRef = useRef<HTMLDivElement>(null);

  // Fields state
  const [formFields, setFormFields] = useState<FormField[]>([]);
  const [fieldsLoading, setFieldsLoading] = useState(false);

  // Synthesis / context state
  const [synthesisText, setSynthesisText] = useState<string>("");
  const [synthesisAvailable, setSynthesisAvailable] = useState<boolean | null>(null);
  const [synthesisLoading, setSynthesisLoading] = useState(false);
  const [synthesisLoadError, setSynthesisLoadError] = useState<string | null>(null);
  const [synthesisGenerating, setSynthesisGenerating] = useState(false);
  const [synthesisDirty, setSynthesisDirty] = useState(false);
  const [synthesisSaving, setSynthesisSaving] = useState(false);
  const [refineInstruction, setRefineInstruction] = useState("");
  const [refineLoading, setRefineLoading] = useState(false);
  const [refineError, setRefineError] = useState<string | null>(null);
  const [isRerunning, setIsRerunning] = useState(false);
  const [backend, setBackend] = useState<BackendInfo | null>(null);
  const [apiStatus, setApiStatus] = useState<ApiStatus>("unknown");

  // Parcours « selon la date » (routes /cases), proposé seulement si l'API l'annonce.
  const [mode, setMode] = useState<Mode>("dossier");
  const [famille, setFamille] = useState<Famille | null>(null);
  const [dateDebut, setDateDebut] = useState("");
  /** Pièces lues, en attente du choix du médecin. */
  const [casePieces, setCasePieces] = useState<CasePieces | null>(null);
  /** Le job en cours vient du parcours « selon la date » : fiche de sélection disponible. */
  const [isCase, setIsCase] = useState(false);
  const [selectionSubmitting, setSelectionSubmitting] = useState(false);
  const casesEnabled = backend?.cases === true;
  // Pendant un traitement ou le choix des pièces : ni nouveau dépôt, ni nouvel envoi.
  const locked = inputsLocked({ isLoading, awaitingSelection: casePieces !== null });

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [chatMessages]);

  // Chargés dès que l'API répond : au démarrage, ou à la fin d'une maintenance.
  useEffect(() => {
    if (apiStatus !== "ok" || availableForms.length > 0) return;
    const fetchForms = async () => {
      try {
        const res = await apiFetch(`${BASE_URL}/forms`);
        if (res.ok) {
          // Pas de choix par défaut : avec une centaine de formulaires, le
          // premier de la liste n'a aucune raison d'être le bon.
          setAvailableForms(formsFromResponse(await res.json()));
        }
      } catch (err) {
        console.error("API injoignable", err);
      }
    };
    fetchForms();
  }, [apiStatus]);

  // /health tells whether the API is up. With the API key (added by the Pages
  // proxy) it also returns the backend version, to compare with the UI's
  // (independent deployments); without the key it only returns
  // {"status": "ok"}. Checked every minute so the banner clears by itself.
  useEffect(() => {
    const fetchHealth = async () => {
      try {
        const res = await apiFetch(`${BASE_URL}/health`);
        if (res.ok) {
          const data = await res.json();
          setBackend((prev) => backendAfterHealth(prev, { ok: true, data }));
          setApiStatus("ok");
          return;
        }
        const body = await res.json().catch(() => null);
        setApiStatus(res.status === 503 && body?.status === "maintenance" ? "maintenance" : "down");
      } catch {
        setApiStatus("down");
      }
      // Échec isolé : le dernier état connu reste (le parcours choisi ne bascule pas).
      setBackend((prev) => backendAfterHealth(prev, { ok: false }));
    };
    fetchHealth();
    const timer = setInterval(fetchHealth, 60_000);
    return () => clearInterval(timer);
  }, []);

  const extractZipToPdfs = async (file: File): Promise<File[]> => {
    const extracted: File[] = [];
    const zip = new JSZip();
    try {
      const loadedZip = await zip.loadAsync(file);
      for (const [filename, zipEntry] of Object.entries(loadedZip.files)) {
        if (!zipEntry.dir && filename.toLowerCase().endsWith(".pdf")) {
          const blob = await zipEntry.async("blob");
          extracted.push(new File([blob], filename, { type: "application/pdf" }));
        }
      }
    } catch (e) {
      console.error(`Erreur ZIP sur ${file.name}`, e);
    }
    return extracted;
  };

  const processEntry = async (entry: any): Promise<File[]> => {
    let foundFiles: File[] = [];
    if (entry.isFile) {
      const file = await new Promise<File>((resolve) => entry.file(resolve));
      if (file.name.toLowerCase().endsWith(".zip")) {
        foundFiles = await extractZipToPdfs(file);
      } else if (file.name.toLowerCase().endsWith(".pdf")) {
        foundFiles.push(file);
      }
    } else if (entry.isDirectory) {
      const dirReader = entry.createReader();
      let allEntries: any[] = [];
      let batch: any[];
      do {
        batch = await new Promise<any[]>((resolve) => dirReader.readEntries(resolve));
        allEntries = [...allEntries, ...batch];
      } while (batch.length > 0);
      for (const child of allEntries) {
        const childFiles = await processEntry(child);
        foundFiles = [...foundFiles, ...childFiles];
      }
    }
    return foundFiles;
  };

  const handleDragOver = (e: DragEvent<HTMLDivElement>) => { e.preventDefault(); setIsDragging(true); };
  const handleDragLeave = (e: DragEvent<HTMLDivElement>) => { e.preventDefault(); setIsDragging(false); };

  const handleDrop = async (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    if (locked || !e.dataTransfer.items) return;
    const entries: FileSystemEntry[] = [];
    for (const item of Array.from(e.dataTransfer.items)) {
      if (item.kind === "file") {
        const entry = item.webkitGetAsEntry();
        if (entry) entries.push(entry);
      }
    }
    let newFiles: File[] = [];
    for (const entry of entries) {
      const extracted = await processEntry(entry);
      newFiles = [...newFiles, ...extracted];
    }
    setReports((prev) => mergeReports(prev, newFiles));
  };

  const fetchFormFields = async (jid: string, token: string) => {
    setFieldsLoading(true);
    try {
      const res = await jobFetch(`${BASE_URL}/fields/${jid}`, token);
      if (res.ok) {
        const data = await res.json();
        setFormFields(data.fields || []);
      }
    } catch (e) {
      console.error("Erreur chargement champs", e);
    } finally {
      setFieldsLoading(false);
    }
  };

  const fetchSynthesis = async (jid: string, token: string) => {
    setSynthesisLoading(true);
    setSynthesisLoadError(null);
    try {
      const res = await jobFetch(`${BASE_URL}/synthesis/${jid}`, token);
      if (res.ok) {
        const data = await res.json();
        setSynthesisAvailable(data.available);
        if (data.available && data.synthesis) {
          setSynthesisText(JSON.stringify(data.synthesis, null, 2));
          setSynthesisDirty(false);
        } else {
          setSynthesisText("");
        }
      } else {
        const err = await res.json().catch(() => ({}));
        setSynthesisLoadError(err.detail || `Erreur ${res.status}`);
      }
    } catch (e: any) {
      setSynthesisLoadError(e.message || "Impossible de charger la synthèse.");
    } finally {
      setSynthesisLoading(false);
    }
  };

  const handleGenerateSynthesis = async () => {
    if (!jobId || !jobToken || synthesisGenerating) return;
    setSynthesisGenerating(true);
    setSynthesisLoadError(null);
    try {
      const res = await jobFetch(`${BASE_URL}/synthesis/${jobId}/generate`, jobToken, {
        method: "POST",
      });
      if (res.ok) {
        const data = await res.json();
        setSynthesisAvailable(true);
        setSynthesisText(JSON.stringify(data.synthesis, null, 2));
        setSynthesisDirty(false);
      } else {
        const err = await res.json().catch(() => ({}));
        setSynthesisLoadError(err.detail || "Erreur lors de la génération.");
      }
    } catch (e: any) {
      setSynthesisLoadError(e.message || "Erreur réseau.");
    } finally {
      setSynthesisGenerating(false);
    }
  };

  // Auto-load synthesis when switching to context tab (only once)
  useEffect(() => {
    if (chatTab === "context" && jobId && jobToken && synthesisAvailable === null && !synthesisLoading) {
      fetchSynthesis(jobId, jobToken);
    }
  }, [chatTab]);

  const handleSaveSynthesis = async () => {
    if (!jobId || !jobToken) return;
    setSynthesisSaving(true);
    try {
      const parsed = JSON.parse(synthesisText);
      await jobFetch(`${BASE_URL}/synthesis/${jobId}/update`, jobToken, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ synthesis: parsed }),
      });
      setSynthesisDirty(false);
    } catch {
      alert("JSON invalide ou erreur de sauvegarde.");
    } finally {
      setSynthesisSaving(false);
    }
  };

  const handleRefineSynthesis = async () => {
    if (!jobId || !jobToken || !refineInstruction.trim()) return;
    setRefineLoading(true);
    setRefineError(null);
    try {
      const res = await jobFetch(`${BASE_URL}/synthesis/${jobId}/refine`, jobToken, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ instruction: refineInstruction.trim() }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Erreur LLM.");
      }
      const data = await res.json();
      setSynthesisText(JSON.stringify(data.suggestion, null, 2));
      setSynthesisDirty(true);
      setRefineInstruction("");
    } catch (e: any) {
      setRefineError(e.message || "Erreur lors de l'amélioration.");
    } finally {
      setRefineLoading(false);
    }
  };

  const handleRerun = async () => {
    if (!jobId || !jobToken || isRerunning) return;
    // Sauvegarder d'abord si modifié
    if (synthesisDirty) await handleSaveSynthesis();
    setIsRerunning(true);
    setError(null);
    setWarnings([]);
    setPdfUrl(null);
    setFormFields([]);
    try {
      const res = await jobFetch(`${BASE_URL}/rerun/${jobId}`, jobToken, {
        method: "POST",
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Erreur re-run.");
      }
      // Reprendre le polling — quand "completed", pdfUrl et fields se mettent à jour
      pollStatus(jobId, jobToken);
    } catch (e: any) {
      setError(e.message || "Erreur lors du re-run.");
      setIsRerunning(false);
    }
  };

  // Le chronomètre bat côté client : une seconde de dérive avec le serveur est
  // sans conséquence, et ça évite un aller-retour par seconde.
  useEffect(() => {
    if (startedAt === null) return;
    setElapsed(Math.floor((Date.now() - startedAt) / 1000));
    const timer = window.setInterval(
      () => setElapsed(Math.floor((Date.now() - startedAt) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [startedAt]);

  const fetchStats = async () => {
    try {
      const res = await apiFetch(`${BASE_URL}/stats`);
      if (res.ok) setStats((await res.json()).global);
    } catch {
      setStats(null);
    }
  };

  useEffect(() => {
    fetchStats();
  }, []);

  const pollStatus = async (jid: string, token: string, failures = 0) => {
    try {
      const res = await jobFetch(`${BASE_URL}/status/${jid}`, token);
      if (res.status === 404) throw new PollFatalError("Tâche introuvable ou expirée.");
      if (!res.ok) throw new Error("Impossible de lire le statut de la tâche.");
      const data = await res.json();
      setStatusMessage(data.message);
      setProgress(data.progress);
      setWarnings(data.warnings ?? []);
      if (data.status === "awaiting_selection") {
        // Pièces lues : le médecin choisit avant le remplissage.
        const piecesRes = await jobFetch(`${BASE_URL}/cases/${jid}/pieces`, token);
        if (!piecesRes.ok) throw new Error("Impossible de lire la liste des pièces.");
        setCasePieces(await piecesRes.json());
        setIsLoading(false);
        setStatusMessage("");
        setProgress(0);
        setStartedAt(null);
      } else if (data.status === "completed") {
        const pdfRes = await jobFetch(`${BASE_URL}/download/${jid}`, token);
        if (!pdfRes.ok) throw new Error("Erreur lors de la récupération du PDF.");
        const blob = await pdfRes.blob();
        setPdfUrl(URL.createObjectURL(blob));
        setIsLoading(false);
        setIsRerunning(false);
        setStatusMessage("");
        setProgress(0);
        setStartedAt(null);
        // La durée fait foi côté serveur : c'est elle qui entre dans la moyenne.
        setLastDuration(data.duration_s ?? Math.floor((Date.now() - (startedAt ?? Date.now())) / 1000));
        fetchStats();
        // Charger champs + synthèse
        fetchFormFields(jid, token);
        fetchSynthesis(jid, token);
      } else if (data.status === "failed") {
        setError(data.message);
        setIsLoading(false);
        setIsRerunning(false);
        setStartedAt(null);
      } else {
        setTimeout(() => pollStatus(jid, token), 2000);
      }
    } catch (err: any) {
      // Une coupure passagère (tunnel, Wi-Fi, redémarrage du proxy) ne doit pas
      // abandonner une tâche qui continue côté serveur : on réessaie en espaçant.
      if (!(err instanceof PollFatalError) && failures < MAX_POLL_FAILURES) {
        setTimeout(() => pollStatus(jid, token, failures + 1), Math.min(2000 * 2 ** failures, 15000));
        return;
      }
      setError(err.message || "Perte de connexion avec le serveur.");
      setIsLoading(false);
      setIsRerunning(false);
      setStartedAt(null);
    }
  };

  const handleProcess = async () => {
    if (!formId) { setError("Choisissez d'abord le formulaire à remplir (champ « Cible », en haut)."); return; }
    if (reports.length === 0) { setError("Ajoutez les rapports du patient."); return; }
    if (locked) return;
    const target = submitRoute(mode, backend?.cases);
    if ("error" in target) { setError(target.error); return; }
    const byDate = target.route === "cases";
    const optionsError = byDate ? caseOptionsError(famille, dateDebut, todayIso()) : null;
    if (optionsError) { setError(optionsError); return; }
    setIsLoading(true);
    setError(null);
    setWarnings([]);
    setPdfUrl(null);
    setProgress(0);
    setStatusMessage("Initialisation de la connexion...");
    setStartedAt(Date.now());
    setLastDuration(null);
    setChatMessages([]);
    setFormFields([]);
    setSynthesisText("");
    setSynthesisDirty(false);
    setJobId(null);
    setJobToken("");
    setChatTab("assistant");
    setIsRerunning(false);
    setCasePieces(null);
    setIsCase(byDate);

    const formData = new FormData();
    formData.append("form_id", formId);
    reports.forEach((file) => formData.append("report_files", file));
    if (byDate && famille) {
      formData.append("famille", famille);
      if (needsStartDate(famille)) formData.append("date_debut", toSwissDate(dateDebut));
    }

    try {
      const response = await apiFetch(`${BASE_URL}/${target.route}`, {
        method: "POST",
        body: formData,
      });
      if (!response.ok) {
        const errData = await response.json().catch(() => null);
        throw new Error(errData?.detail || `Erreur serveur : ${response.status}`);
      }
      const data = await response.json();
      if (data.job_id) {
        setJobId(data.job_id);
        setJobToken(data.token || "");
        pollStatus(data.job_id, data.token || "");
      } else {
        throw new Error("Job ID manquant dans la réponse.");
      }
    } catch (err: any) {
      setError(err.message || "Erreur lors du traitement.");
      setIsLoading(false);
    }
  };

  const handleChatSend = async (overrideMessage?: string) => {
    const userMsg = (overrideMessage ?? chatInput).trim();
    if (!userMsg || !jobId || chatLoading) return;
    if (!overrideMessage) setChatInput("");
    // Switch to assistant tab if sending from fields tab
    setChatTab("assistant");

    const newHistory = [...chatMessages, { role: "user" as const, content: userMsg }];
    setChatMessages([...newHistory, { role: "assistant" as const, content: "" }]);
    setChatLoading(true);

    try {
      const res = await jobFetch(`${BASE_URL}/chat`, jobToken, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_id: jobId,
          message: userMsg,
          history: chatMessages.map((m) => ({ role: m.role, content: m.content })),
        }),
      });

      if (!res.ok || !res.body) throw new Error("Erreur de connexion au chatbot.");

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() ?? "";

        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed.startsWith("data:")) continue;
          const payload = trimmed.slice(5).trim();
          if (!payload || payload === "[DONE]") continue;
          try {
            const parsed = JSON.parse(payload);
            const delta = parsed?.choices?.[0]?.delta?.content ?? "";
            if (delta) {
              setChatMessages((prev) => {
                const updated = [...prev];
                const last = updated[updated.length - 1];
                if (!last) return prev;
                updated[updated.length - 1] = { ...last, content: last.content + delta };
                return updated;
              });
            }
          } catch { /* ignore malformed SSE lines */ }
        }
      }
    } catch {
      setChatMessages((prev) => {
        const updated = [...prev];
        updated[updated.length - 1] = {
          role: "assistant",
          content: "Désolé, une erreur est survenue. Veuillez réessayer.",
        };
        return updated;
      });
    } finally {
      setChatLoading(false);
    }
  };

  const handleSubmitSelection = async (ids: string[]) => {
    if (!jobId || !jobToken || selectionSubmitting) return;
    setSelectionSubmitting(true);
    setError(null);
    try {
      const res = await jobFetch(`${BASE_URL}/cases/${jobId}/selection`, jobToken, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ retenues: ids }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "La sélection n'a pas pu être envoyée.");
      }
      setCasePieces(null);
      setIsLoading(true);
      setStartedAt(Date.now());
      setStatusMessage("Remplissage en préparation...");
      pollStatus(jobId, jobToken);
    } catch (e: any) {
      setError(e.message || "La sélection n'a pas pu être envoyée.");
    } finally {
      setSelectionSubmitting(false);
    }
  };

  const handleDownloadSheet = async () => {
    if (!jobId || !jobToken) return;
    try {
      const res = await jobFetch(`${BASE_URL}/cases/${jobId}/selection`, jobToken);
      if (!res.ok) throw new Error("Fiche de sélection indisponible.");
      const sheet: SelectionSheet = await res.json();
      const url = URL.createObjectURL(new Blob([sheetAsText(sheet)], { type: "text/plain;charset=utf-8" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = `Fiche_selection_${formId}.txt`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (e: any) {
      setError(e.message || "Fiche de sélection indisponible.");
    }
  };

  // « Recommencer » pendant le choix des pièces : le cas est effacé côté serveur
  // tout de suite (texte et fiches), puis l'écran revient à zéro.
  const handleAbandon = async () => {
    if (jobId && jobToken) {
      await jobFetch(`${BASE_URL}/cases/${jobId}/abandon`, jobToken, { method: "POST" }).catch(() => null);
    }
    handleReset();
  };

  const handleReset = () => {
    setReports([]);
    setPdfUrl(null);
    setError(null);
    setStatusMessage("");
    setProgress(0);
    setIsLoading(false);
    setChatMessages([]);
    setFormFields([]);
    setSynthesisText("");
    setSynthesisAvailable(null);
    setSynthesisDirty(false);
    setIsRerunning(false);
    setJobId(null);
    setJobToken("");
    setChatInput("");
    setChatTab("assistant");
    setCasePieces(null);
    setIsCase(false);
  };

  const fieldGroups = groupBySection(formFields);
  const filledCount = formFields.filter((f) => f.value).length;

  return (
    <div className="min-h-screen bg-[#FDFDFD] p-6 md:p-10 text-zinc-900 selection:bg-emerald-100 selection:text-emerald-900 font-sans">
      <div className="max-w-7xl mx-auto space-y-6">

        {/* HEADER */}
        <header className="flex flex-col md:flex-row md:items-center justify-between bg-white p-5 rounded-sm border border-zinc-200 gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight flex items-center gap-3">
              <img src="/logo.png" alt="DoctorFill" className="w-10 h-10 rounded-md shadow-sm border border-zinc-200" />
              doctorfill-dev.
            </h1>
            <div className="flex items-center gap-2 mt-1.5 flex-wrap">
              <Server className="w-3.5 h-3.5 text-zinc-400" />
              <p className="text-xs font-mono text-zinc-500 uppercase tracking-wider">Nvidia DGX Spark</p>
              <span className="text-xs font-mono text-zinc-300">//</span>
              <BuildTag
                label="ui"
                version={UI_BUILD.version}
                commit={UI_BUILD.commit}
                builtAt={UI_BUILD.builtAt}
                detail="Interface — build Cloudflare Pages"
              />
              <span className="text-xs font-mono text-zinc-300">//</span>
              {backend ? (
                <BuildTag
                  label="api"
                  version={backend.version}
                  commit={backend.commit}
                  builtAt={backend.built_at}
                  detail={`Backend ${backend.model} — ${backend.forms} formulaire(s)`}
                  stale={backend.version !== UI_BUILD.version}
                  staleDetail={`Interface en v${UI_BUILD.version}, backend en v${backend.version} : un des deux déploiements est en retard.`}
                />
              ) : (
                <span className="text-xs font-mono text-zinc-400 tracking-wider">api —</span>
              )}
            </div>
          </div>
          <div className="flex items-center gap-3 bg-zinc-50/50 p-1.5 rounded-sm border border-zinc-200">
            <label className="text-xs font-mono text-zinc-500 uppercase tracking-wider pl-3">Cible :</label>
            <FormPicker
              forms={availableForms}
              value={formId}
              onChange={setFormId}
              loading={availableForms.length === 0}
            />
          </div>
        </header>

        {(apiStatus === "maintenance" || apiStatus === "down") && (
          <div role="status" className="flex items-start gap-3 bg-amber-50 border border-amber-200 text-amber-800 rounded-sm px-4 py-3 text-sm">
            <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />
            <div>
              <p className="font-medium">
                {apiStatus === "maintenance"
                  ? "DoctorFill est en maintenance."
                  : "DoctorFill est momentanément indisponible."}
              </p>
              <p className="text-amber-700">
                Réessayez dans quelques minutes : cette page se met à jour d'elle-même.
              </p>
            </div>
          </div>
        )}

        {/* MAIN GRID */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">

          {/* LEFT — INPUTS */}
          <div className="lg:col-span-5 flex flex-col gap-6">
            <Card className="flex-1 shadow-none rounded-sm border-zinc-200 flex flex-col bg-white">
              <CardHeader className="pb-3 border-b border-zinc-100 mb-4">
                <CardTitle className="text-base font-semibold">Sources de données</CardTitle>
              </CardHeader>
              <CardContent className="flex-1 flex flex-col gap-4">
                {(casesEnabled || mode === "date") && (
                  <div className="flex flex-col gap-3 pb-4 border-b border-zinc-100">
                    <div role="tablist" aria-label="Pièces à utiliser" className="grid grid-cols-2 gap-1 p-1 bg-zinc-100 rounded-sm">
                      {([["dossier", "Tout le dossier"], ["date", "Selon la date"]] as const).map(([id, label]) => (
                        <button
                          key={id}
                          type="button"
                          role="tab"
                          aria-selected={mode === id}
                          disabled={locked}
                          onClick={() => setMode(id)}
                          className={`h-8 rounded-sm text-sm font-medium transition-colors disabled:opacity-50 ${
                            mode === id ? "bg-white text-zinc-900 shadow-sm" : "text-zinc-500 hover:text-zinc-800"
                          }`}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                    {mode === "date" && !casesEnabled && (
                      <p role="status" className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-sm px-3 py-2">
                        Tri par date indisponible pour le moment : rien ne sera envoyé dans ce mode.
                      </p>
                    )}
                    {mode === "date" && (
                      <CaseOptions
                        famille={famille}
                        onFamille={setFamille}
                        dateDebut={dateDebut}
                        onDateDebut={setDateDebut}
                        maxDate={todayIso()}
                        disabled={locked}
                      />
                    )}
                  </div>
                )}
                <div
                  onDragOver={handleDragOver}
                  onDragLeave={handleDragLeave}
                  onDrop={handleDrop}
                  aria-disabled={locked}
                  className={`flex-1 flex flex-col items-center justify-center border border-dashed rounded-sm transition-all duration-200 p-8 text-center min-h-[200px]
                    ${locked ? "opacity-50 cursor-not-allowed border-zinc-300 bg-zinc-50/50"
                      : isDragging ? "border-emerald-500 bg-emerald-50/50 scale-[1.02]" : "border-zinc-300 bg-zinc-50/50 hover:bg-zinc-100/50"}`}
                >
                  <FolderArchive className={`w-10 h-10 mb-4 transition-colors ${isDragging ? "text-emerald-600" : "text-zinc-400"}`} strokeWidth={1.5} />
                  <h3 className="font-semibold text-zinc-800 text-sm mb-1">Dépôt sécurisé</h3>
                  <p className="text-xs text-zinc-500 max-w-[250px] leading-relaxed">Glissez vos dossiers, archives ZIP ou PDF. Traitement local strict.</p>
                </div>

                {reports.length > 0 && (
                  <div className="bg-white border border-zinc-200 rounded-sm p-3 flex flex-col max-h-[220px]">
                    <div className="flex justify-between items-center mb-2 pb-2 border-b border-zinc-100">
                      <span className="text-xs font-semibold text-zinc-700">{reports.length} document(s) en file d'attente</span>
                      <button onClick={handleReset} disabled={locked} className="disabled:opacity-50 disabled:cursor-not-allowed text-[10px] text-red-600 hover:text-red-700 flex items-center font-medium uppercase tracking-wider bg-red-50 px-2 py-1 rounded-sm transition-colors">
                        <Trash2 className="w-3 h-3 mr-1" /> Purger
                      </button>
                    </div>
                    <div className="overflow-y-auto space-y-1 pr-1 custom-scrollbar">
                      {reports.map((f, i) => (
                        <div key={i} className="text-xs text-zinc-600 truncate flex items-center p-2 bg-zinc-50 border border-zinc-100 rounded-sm">
                          <FileText className="w-3.5 h-3.5 mr-2 text-zinc-400 shrink-0" />
                          {f.name}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {error && (
                  <div className="text-sm text-red-700 font-medium bg-red-50 border border-red-200 p-3 rounded-sm flex items-start">
                    <span className="mr-2">⚠️</span> {error}
                  </div>
                )}

                {!error && warnings.length > 0 && (
                  <div className="text-xs text-amber-800 bg-amber-50 border border-amber-200 p-3 rounded-sm space-y-1">
                    {warnings.map((w, i) => (
                      <div key={i} className="flex items-start">
                        <span className="mr-2">⚠️</span> {w}
                      </div>
                    ))}
                  </div>
                )}

                <div className="space-y-3 mt-2 pt-4 border-t border-zinc-100">
                  {casePieces && (
                    <div className="flex items-center justify-between gap-3 text-xs text-zinc-600 bg-zinc-50 border border-zinc-200 rounded-sm px-3 py-2">
                      <span>Pièces en attente de votre choix, à droite.</span>
                      <Button
                        onClick={handleAbandon}
                        variant="outline"
                        size="sm"
                        className="h-7 rounded-sm border-zinc-300 bg-white text-xs font-medium"
                      >
                        Recommencer
                      </Button>
                    </div>
                  )}
                  <Button
                    onClick={handleProcess}
                    disabled={locked || reports.length === 0}
                    className="w-full bg-zinc-900 hover:bg-zinc-800 text-white font-medium rounded-sm h-11 text-sm transition-all relative overflow-hidden disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {isLoading && (
                      <div className="absolute top-0 left-0 h-full bg-emerald-600 transition-all duration-500 ease-out" style={{ width: `${progress}%` }} />
                    )}
                    {isLoading ? (
                      <span className="relative z-10 flex items-center">
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                        Traitement asynchrone... {progress}%
                      </span>
                    ) : (
                      <span className="relative z-10 flex items-center">
                        {mode === "date" ? "Lire les pièces" : "Exécuter la pipeline"}
                        <ChevronRight className="ml-2 h-4 w-4" />
                      </span>
                    )}
                  </Button>
                  {isLoading && statusMessage && (
                    <div className="flex items-center justify-center gap-2 text-xs font-mono text-zinc-500 bg-zinc-50 border border-zinc-200 py-2 rounded-sm">
                      <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse"></span>
                      {statusMessage}
                    </div>
                  )}
                  <DureeIndicateur
                    running={isLoading}
                    elapsed={elapsed}
                    lastDuration={lastDuration}
                    stats={stats}
                  />
                </div>
              </CardContent>
            </Card>
          </div>

          {/* RIGHT — PDF VIEWER */}
          <div className="lg:col-span-7">
            <Card className="h-[750px] flex flex-col shadow-none border-zinc-200 rounded-sm overflow-hidden bg-white">
              <CardHeader className="bg-zinc-50/50 border-b border-zinc-200 py-3 flex flex-row items-center justify-between space-y-0">
                <CardTitle className="text-sm font-semibold text-zinc-800">
                  {casePieces ? "Choix des pièces" : "Formulaire rempli"}
                </CardTitle>
                {pdfUrl && (
                  <div className="flex items-center gap-2">
                    {isCase && (
                      <Button
                        onClick={handleDownloadSheet}
                        variant="outline"
                        size="sm"
                        className="h-8 rounded-sm border-zinc-300 bg-white text-xs font-medium hover:bg-zinc-50 hover:text-zinc-900"
                      >
                        Télécharger la fiche de sélection
                      </Button>
                    )}
                    <a href={pdfUrl} download={`Final_${formId}.pdf`}>
                      <Button variant="outline" size="sm" className="h-8 rounded-sm border-zinc-300 bg-white text-xs font-medium hover:bg-zinc-50 hover:text-zinc-900">
                        Télécharger
                      </Button>
                    </a>
                  </div>
                )}
              </CardHeader>
              <CardContent className={`flex-1 flex flex-col p-0 relative overflow-hidden ${
                casePieces ? "bg-white" : "items-center justify-center bg-zinc-100"
              }`}>
                {casePieces ? (
                  <PiecesSelection
                    key={jobId ?? ""}
                    data={casePieces}
                    onSubmit={handleSubmitSelection}
                    submitting={selectionSubmitting}
                  />
                ) : pdfUrl ? (
                  <PdfViewer url={pdfUrl} />
                ) : (
                  <div className="text-zinc-400 flex flex-col items-center space-y-4">
                    <div className="w-16 h-16 rounded-sm border border-zinc-200 bg-white shadow-sm flex items-center justify-center">
                      <FileCheck className="w-8 h-8 text-zinc-300" strokeWidth={1.5} />
                    </div>
                    <p className="text-xs font-medium tracking-wide uppercase text-zinc-400">En attente de génération</p>
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </div>

        {/* CHAT + FIELDS PANEL — visible once form is generated */}
        {pdfUrl && jobId && (
          <Card className="shadow-none rounded-sm border-zinc-200 bg-white">

            {/* Tab bar */}
            <div className="flex items-center border-b border-zinc-100">
              <button
                onClick={() => setChatTab("assistant")}
                className={`flex items-center gap-2 px-5 py-3 text-sm font-medium border-b-2 transition-colors ${
                  chatTab === "assistant"
                    ? "border-emerald-500 text-zinc-900"
                    : "border-transparent text-zinc-400 hover:text-zinc-700"
                }`}
              >
                <MessageSquare className="w-4 h-4" />
                Assistant médical
              </button>
              <button
                onClick={() => setChatTab("fields")}
                className={`flex items-center gap-2 px-5 py-3 text-sm font-medium border-b-2 transition-colors ${
                  chatTab === "fields"
                    ? "border-emerald-500 text-zinc-900"
                    : "border-transparent text-zinc-400 hover:text-zinc-700"
                }`}
              >
                <ClipboardList className="w-4 h-4" />
                Résultats
                {filledCount > 0 && (
                  <span className="ml-1 text-[10px] bg-emerald-100 text-emerald-700 border border-emerald-200 rounded-full px-1.5 py-0.5 font-mono">
                    {filledCount}/{formFields.length}
                  </span>
                )}
              </button>
              <button
                onClick={() => setChatTab("context")}
                className={`flex items-center gap-2 px-5 py-3 text-sm font-medium border-b-2 transition-colors ${
                  chatTab === "context"
                    ? "border-emerald-500 text-zinc-900"
                    : "border-transparent text-zinc-400 hover:text-zinc-700"
                }`}
              >
                <Brain className="w-4 h-4" />
                Contexte global
                {synthesisDirty && (
                  <span className="ml-1 w-1.5 h-1.5 rounded-full bg-amber-400 inline-block" title="Modifications non sauvegardées" />
                )}
              </button>
            </div>

            {/* TAB: ASSISTANT */}
            {chatTab === "assistant" && (
              <CardContent className="p-0 flex flex-col">
                <div className="flex flex-col gap-4 p-5 min-h-[220px] max-h-[520px] overflow-y-auto custom-scrollbar">
                  {chatMessages.length === 0 ? (
                    <div className="flex flex-col items-center justify-center py-10 text-zinc-400 gap-3">
                      <Bot className="w-8 h-8" strokeWidth={1.5} />
                      <p className="text-sm text-center max-w-sm leading-relaxed">
                        Le dossier médical est chargé. Posez vos questions sur les diagnostics, les périodes d'incapacité, les traitements, etc.
                      </p>
                      {/* Quick suggestions */}
                      <div className="flex flex-wrap gap-2 justify-center mt-2">
                        {["Quels sont tous les diagnostics ?", "Quelle est la période d'incapacité ?", "Qui est le médecin traitant ?"].map((q) => (
                          <button
                            key={q}
                            onClick={() => handleChatSend(q)}
                            className="text-xs border border-zinc-200 bg-zinc-50 hover:bg-zinc-100 text-zinc-600 rounded-sm px-3 py-1.5 transition-colors"
                          >
                            {q}
                          </button>
                        ))}
                      </div>
                    </div>
                  ) : (
                    chatMessages.map((msg, i) => (
                      <div key={i} className={`flex gap-3 ${msg.role === "user" ? "flex-row-reverse" : "flex-row"}`}>
                        <div className={`w-7 h-7 rounded-sm shrink-0 flex items-center justify-center border ${
                          msg.role === "user"
                            ? "bg-zinc-900 border-zinc-700"
                            : "bg-emerald-50 border-emerald-200"
                        }`}>
                          {msg.role === "user"
                            ? <User className="w-3.5 h-3.5 text-white" />
                            : <Bot className="w-3.5 h-3.5 text-emerald-600" />
                          }
                        </div>
                        <div className={`max-w-[80%] rounded-sm px-4 py-2.5 text-sm leading-relaxed border ${
                          msg.role === "user"
                            ? "bg-zinc-900 text-white border-zinc-700"
                            : "bg-zinc-50 text-zinc-800 border-zinc-200"
                        }`}>
                          {msg.role === "assistant" && !msg.content ? (
                            <span className="flex items-center gap-1.5 text-zinc-400">
                              <Loader2 className="w-3.5 h-3.5 animate-spin" />
                              Analyse en cours...
                            </span>
                          ) : msg.role === "assistant" ? (
                            <div className="prose prose-sm prose-zinc max-w-none
                              prose-headings:font-semibold prose-headings:text-zinc-800
                              prose-p:my-1 prose-ul:my-1 prose-li:my-0.5
                              prose-strong:text-zinc-900 prose-code:bg-zinc-100
                              prose-code:px-1 prose-code:rounded prose-code:text-xs">
                              <ReactMarkdown>{msg.content}</ReactMarkdown>
                            </div>
                          ) : (
                            msg.content
                          )}
                        </div>
                        {/* Bouton copier — uniquement pour les messages assistant terminés */}
                        {msg.role === "assistant" && msg.content && (
                          <div className="self-end mb-0.5">
                            <CopyButton text={msg.content} />
                          </div>
                        )}
                      </div>
                    ))
                  )}
                  <div ref={chatEndRef} />
                </div>

                {/* Input */}
                <div className="border-t border-zinc-100 p-4 flex gap-3">
                  <input
                    type="text"
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); handleChatSend(); } }}
                    placeholder="Ex: Quels sont tous les diagnostics du patient ?"
                    disabled={chatLoading}
                    className="flex-1 h-10 px-3 text-sm rounded-sm border border-zinc-300 bg-white outline-none focus:ring-1 focus:ring-emerald-500 disabled:opacity-50 transition-all placeholder:text-zinc-400"
                  />
                  <Button
                    onClick={() => handleChatSend()}
                    disabled={chatLoading || !chatInput.trim()}
                    className="h-10 px-4 bg-zinc-900 hover:bg-zinc-800 text-white rounded-sm text-sm font-medium disabled:opacity-50"
                  >
                    {chatLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                  </Button>
                </div>
              </CardContent>
            )}

            {/* TAB: FIELDS */}
            {chatTab === "fields" && (
              <CardContent className="p-0">
                {fieldsLoading ? (
                  <div className="flex items-center justify-center py-16 text-zinc-400 gap-2">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span className="text-sm">Chargement des résultats...</span>
                  </div>
                ) : formFields.length === 0 ? (
                  <div className="flex items-center justify-center py-16 text-zinc-400 text-sm">
                    Aucun résultat disponible.
                  </div>
                ) : (
                  <div className="max-h-[560px] overflow-y-auto custom-scrollbar divide-y divide-zinc-100">
                    {Object.entries(fieldGroups).sort(([a], [b]) => Number(a) - Number(b)).map(([section, fields]) => (
                      <div key={section}>
                        <div className="px-5 py-2 bg-zinc-50 border-b border-zinc-100">
                          <span className="text-xs font-mono font-semibold text-zinc-500 uppercase tracking-wider">
                            Section {section}
                          </span>
                        </div>
                        <div className="divide-y divide-zinc-50">
                          {fields.map((f) => (
                            <div key={f.id} className="px-5 py-3.5 flex items-start gap-4 hover:bg-zinc-50/50 group transition-colors">
                              <div className="flex-1 min-w-0">
                                {/* Descriptif / question du champ */}
                                <p className="text-xs font-medium text-zinc-700 mb-1 leading-snug">{f.label}</p>
                                {f.question && (
                                  <p className="text-[11px] text-zinc-400 mb-1.5 leading-snug">{f.question}</p>
                                )}
                                {/* Valeur extraite, avec son rattachement au dossier */}
                                {f.value ? (
                                  <div className="flex items-start gap-2">
                                    <p className="text-sm font-semibold text-zinc-900 break-words">{f.value}</p>
                                    {f.grounding && <GroundingBadge grounding={f.grounding} />}
                                  </div>
                                ) : (
                                  <p className="text-sm text-zinc-300 italic">Non renseigné</p>
                                )}
                                {/* Passage source, fragment exact surligné */}
                                {f.value && <SourceEvidence field={f} />}
                              </div>
                              {/* Actions hover */}
                              <div className="shrink-0 flex items-center gap-1.5 opacity-0 group-hover:opacity-100 transition-opacity self-start pt-0.5">
                                <span className="text-[9px] font-mono text-zinc-300 select-none">{f.id}</span>
                                <button
                                  onClick={() => handleChatSend(`Explique-moi la valeur du champ "${f.label}" : ${f.value ?? "non renseigné"}`)}
                                  title="Poser une question sur ce champ"
                                  className="p-1.5 rounded-sm border border-zinc-200 hover:border-emerald-400 hover:text-emerald-600 text-zinc-400 transition-colors"
                                >
                                  <MessageSquare className="w-3.5 h-3.5" />
                                </button>
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </CardContent>
            )}

            {/* TAB: CONTEXT */}
            {chatTab === "context" && (
              <CardContent className="p-5 flex flex-col gap-5">

                {/* Explanation */}
                <div className="flex items-start gap-3 bg-zinc-50 border border-zinc-200 rounded-sm p-3.5 text-xs text-zinc-600 leading-relaxed">
                  <Brain className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
                  <span>
                    La synthèse médicale est le contexte global utilisé pour remplir le formulaire.
                    Vous pouvez la modifier directement ou utiliser l'assistant pour l'améliorer, puis relancer le remplissage.
                    <strong className="text-zinc-800"> La session expire après 1h.</strong>
                  </span>
                </div>

                {/* JSON Editor */}
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between">
                    <label className="text-xs font-semibold text-zinc-700 uppercase tracking-wider flex items-center gap-2">
                      Synthèse médicale
                      {synthesisLoading && <Loader2 className="w-3.5 h-3.5 animate-spin text-zinc-400" />}
                    </label>
                    <div className="flex items-center gap-2">
                      {synthesisDirty && (
                        <span className="text-[10px] text-amber-600 font-medium flex items-center gap-1">
                          <span className="w-1.5 h-1.5 rounded-full bg-amber-400 inline-block" />
                          Non sauvegardé
                        </span>
                      )}
                      {!synthesisLoading && jobId && jobToken && (
                        <button
                          onClick={() => fetchSynthesis(jobId, jobToken)}
                          className="text-[10px] text-zinc-400 hover:text-emerald-600 flex items-center gap-1 transition-colors"
                          title="Recharger depuis le serveur"
                        >
                          <RefreshCw className="w-3 h-3" /> Recharger
                        </button>
                      )}
                    </div>
                  </div>

                  {synthesisLoadError && (
                    <div className="flex items-center gap-2 text-xs text-red-600 bg-red-50 border border-red-200 rounded-sm px-3 py-2">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                      {synthesisLoadError}
                      {jobId && jobToken && (
                        <button onClick={() => fetchSynthesis(jobId, jobToken)} className="ml-auto underline hover:no-underline">
                          Réessayer
                        </button>
                      )}
                    </div>
                  )}

                  {synthesisLoading ? (
                    <div className="w-full h-72 bg-zinc-50 border border-zinc-200 rounded-sm flex items-center justify-center gap-2 text-zinc-400 text-sm">
                      <Loader2 className="w-4 h-4 animate-spin" />
                      Chargement de la synthèse...
                    </div>
                  ) : synthesisAvailable === false ? (
                    /* Synthèse non générée — proposer de la créer */
                    <div className="w-full h-72 bg-zinc-50 border border-dashed border-zinc-300 rounded-sm flex flex-col items-center justify-center gap-4 text-center px-8">
                      <div className="w-10 h-10 rounded-sm bg-amber-50 border border-amber-200 flex items-center justify-center">
                        <AlertTriangle className="w-5 h-5 text-amber-500" />
                      </div>
                      <div>
                        <p className="text-sm font-medium text-zinc-700 mb-1">Synthèse médicale non disponible</p>
                        <p className="text-xs text-zinc-400 max-w-xs leading-relaxed">
                          La synthèse n'a pas pu être générée lors du traitement initial. Vous pouvez la générer maintenant depuis les documents OCR sauvegardés.
                        </p>
                      </div>
                      <Button
                        onClick={handleGenerateSynthesis}
                        disabled={synthesisGenerating}
                        className="h-9 px-5 bg-emerald-700 hover:bg-emerald-600 text-white rounded-sm text-sm font-medium gap-2"
                      >
                        {synthesisGenerating
                          ? <><Loader2 className="w-3.5 h-3.5 animate-spin" /> Génération en cours...</>
                          : <><Wand2 className="w-3.5 h-3.5" /> Générer la synthèse</>}
                      </Button>
                    </div>
                  ) : (
                    <textarea
                      value={synthesisText}
                      onChange={(e) => { setSynthesisText(e.target.value); setSynthesisDirty(true); }}
                      className="w-full h-72 font-mono text-xs text-zinc-800 bg-zinc-50 border border-zinc-200 rounded-sm p-3 resize-y outline-none focus:ring-1 focus:ring-emerald-500 transition-all leading-relaxed"
                      spellCheck={false}
                      placeholder="Chargement..."
                    />
                  )}
                </div>

                {/* LLM Refinement */}
                <div className="flex flex-col gap-2">
                  <label className="text-xs font-semibold text-zinc-700 uppercase tracking-wider flex items-center gap-1.5">
                    <Wand2 className="w-3.5 h-3.5 text-emerald-600" />
                    Améliorer avec l'IA
                  </label>
                  <div className="flex gap-2">
                    <input
                      type="text"
                      value={refineInstruction}
                      onChange={(e) => { setRefineInstruction(e.target.value); setRefineError(null); }}
                      onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); handleRefineSynthesis(); } }}
                      placeholder='Ex: "Ajouter un diagnostic M54.5 Lombalgie depuis janvier 2024" ou "Corriger le taux d incapacite a 50%"'
                      disabled={refineLoading}
                      className="flex-1 h-10 px-3 text-sm rounded-sm border border-zinc-300 bg-white outline-none focus:ring-1 focus:ring-emerald-500 disabled:opacity-50 transition-all placeholder:text-zinc-400"
                    />
                    <Button
                      onClick={handleRefineSynthesis}
                      disabled={refineLoading || !refineInstruction.trim()}
                      className="h-10 px-4 bg-emerald-700 hover:bg-emerald-600 text-white rounded-sm text-sm font-medium disabled:opacity-50 gap-2"
                    >
                      {refineLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Wand2 className="w-4 h-4" />}
                      {refineLoading ? "Analyse..." : "Suggérer"}
                    </Button>
                  </div>
                  {refineError && (
                    <div className="flex items-center gap-2 text-xs text-red-600 bg-red-50 border border-red-200 rounded-sm px-3 py-2">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                      {refineError}
                    </div>
                  )}
                  {refineLoading && (
                    <p className="text-[11px] text-zinc-400 font-mono">Le LLM analyse et reformule la synthèse...</p>
                  )}
                </div>

                {/* Actions */}
                <div className="flex items-center gap-3 pt-2 border-t border-zinc-100">
                  <Button
                    onClick={handleSaveSynthesis}
                    disabled={synthesisSaving || !synthesisDirty}
                    variant="outline"
                    className="h-9 px-4 rounded-sm border-zinc-300 text-sm font-medium gap-2 disabled:opacity-40"
                  >
                    {synthesisSaving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                    {synthesisSaving ? "Sauvegarde..." : "Sauvegarder"}
                  </Button>
                  <Button
                    onClick={handleRerun}
                    disabled={isRerunning}
                    className="h-9 px-4 bg-zinc-900 hover:bg-zinc-800 text-white rounded-sm text-sm font-medium gap-2 disabled:opacity-50"
                  >
                    {isRerunning ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
                    {isRerunning ? "Re-run en cours..." : "Relancer le remplissage"}
                  </Button>
                  {isRerunning && (
                    <span className="text-xs font-mono text-zinc-400 flex items-center gap-1.5">
                      <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
                      {statusMessage || "Traitement..."}
                    </span>
                  )}
                </div>

              </CardContent>
            )}

          </Card>
        )}

      </div>
    </div>
  );
}
