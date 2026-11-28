"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { Card, Empty, ErrorBox, PageHeader, StatusBadge, buttonPrimary, buttonSecondary, inputClass } from "@/components/ui";
import { formatDate, rkjo, type WorkflowRun, type WorkflowTemplate } from "@/lib/rkjo-client";

const ACTIVE = new Set(["pending", "running"]);
const POLL_MS = 3000;

export default function WorkflowsPage() {
  const router = useRouter();
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [templatesError, setTemplatesError] = useState<string | null>(null);
  const [runs, setRuns] = useState<WorkflowRun[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  const [selected, setSelected] = useState<string>("");
  const [input, setInput] = useState("{}");
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);

  const refreshRuns = useCallback(async () => {
    try {
      const page = await rkjo.listRuns();
      setRuns(page.items);
      setCursor(page.next_cursor ?? null);
      setRunsError(null);
    } catch (err) {
      setRunsError(err instanceof Error ? err.message : "Erreur inattendue");
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    rkjo
      .listWorkflows()
      .then((page) => {
        setTemplates(page.items);
        if (page.items[0]) setSelected((current) => current || page.items[0].name);
      })
      .catch((err) => setTemplatesError(err instanceof Error ? err.message : "Erreur inattendue"));
    // Initial fetch of the run list on mount.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refreshRuns();
  }, [refreshRuns]);

  const hasActive = runs.some((run) => ACTIVE.has(run.status));
  useEffect(() => {
    if (!hasActive) return;
    const timer = setInterval(() => void refreshRuns(), POLL_MS);
    return () => clearInterval(timer);
  }, [hasActive, refreshRuns]);

  async function loadMore() {
    if (!cursor) return;
    try {
      const page = await rkjo.listRuns(cursor);
      setRuns((current) => [...current, ...page.items]);
      setCursor(page.next_cursor ?? null);
    } catch (err) {
      setRunsError(err instanceof Error ? err.message : "Erreur inattendue");
    }
  }

  async function onStart(event: FormEvent) {
    event.preventDefault();
    let parsed: Record<string, unknown>;
    try {
      parsed = input.trim() ? JSON.parse(input) : {};
    } catch {
      return setStartError("Les paramètres doivent être du JSON valide.");
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return setStartError("Les paramètres doivent être un objet JSON, par exemple {\"dossier\": \"123\"}.");
    }
    setStarting(true);
    setStartError(null);
    try {
      const run = await rkjo.startRun(selected, parsed);
      router.push(`/workflows/runs/${encodeURIComponent(run.id)}`);
    } catch (err) {
      setStartError(err instanceof Error ? err.message : "Erreur inattendue");
      setStarting(false);
    }
  }

  const current = templates.find((t) => t.name === selected);

  return (
    <>
      <PageHeader title="Workflows" subtitle="Lance un workflow et suis son exécution." />

      <div className="grid gap-6 lg:grid-cols-[20rem_minmax(0,1fr)]">
        <Card title="Lancer">
          <ErrorBox error={templatesError} />
          {!templatesError && templates.length === 0 && (
            <Empty>Aucun workflow configuré pour ton espace. Un administrateur doit en définir un.</Empty>
          )}
          {templates.length > 0 && (
            <form onSubmit={onStart} className="space-y-4">
              <div>
                <label htmlFor="workflow" className="mb-1 block text-xs font-medium text-zinc-700">
                  Workflow
                </label>
                <select id="workflow" value={selected} onChange={(e) => setSelected(e.target.value)} className={inputClass}>
                  {templates.map((t) => (
                    <option key={t.name} value={t.name}>
                      {t.name}
                    </option>
                  ))}
                </select>
                {current?.description && <p className="mt-1 text-xs text-zinc-500">{current.description}</p>}
              </div>
              <div>
                <label htmlFor="input" className="mb-1 block text-xs font-medium text-zinc-700">
                  Paramètres (JSON)
                </label>
                <textarea
                  id="input"
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  rows={6}
                  spellCheck={false}
                  className={`${inputClass} font-mono text-xs`}
                />
              </div>
              <button type="submit" disabled={starting || !selected} className={`${buttonPrimary} w-full`}>
                {starting ? "Lancement…" : "Lancer"}
              </button>
              <ErrorBox error={startError} />
            </form>
          )}
        </Card>

        <Card
          title="Exécutions récentes"
          actions={
            <button className={buttonSecondary} onClick={() => void refreshRuns()}>
              Actualiser
            </button>
          }
        >
          <ErrorBox error={runsError} />
          {loaded && !runsError && runs.length === 0 && <Empty>Aucune exécution pour l&apos;instant.</Empty>}
          {runs.length > 0 && (
            <ul className="-mx-5 divide-y divide-zinc-100">
              {runs.map((run) => (
                <li key={run.id}>
                  <Link
                    href={`/workflows/runs/${encodeURIComponent(run.id)}`}
                    className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-zinc-50"
                  >
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium text-zinc-900">{run.workflow}</div>
                      <div className="truncate font-mono text-xs text-zinc-500">{run.id}</div>
                    </div>
                    <div className="flex shrink-0 items-center gap-3">
                      <span className="hidden text-xs text-zinc-500 sm:inline">{formatDate(run.created_at)}</span>
                      <StatusBadge status={run.status} />
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          )}
          {cursor && (
            <button className={`${buttonSecondary} mt-4`} onClick={() => void loadMore()}>
              Voir plus
            </button>
          )}
        </Card>
      </div>
    </>
  );
}
