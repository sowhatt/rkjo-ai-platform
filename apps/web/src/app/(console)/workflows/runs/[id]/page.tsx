"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";

import { Card, ErrorBox, StatusBadge, buttonSecondary } from "@/components/ui";
import { formatDate, rkjo, type WorkflowRun } from "@/lib/rkjo-client";

const ACTIVE = new Set(["pending", "running"]);
const POLL_MS = 2000;

export default function RunPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [run, setRun] = useState<WorkflowRun | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setRun(await rkjo.getRun(id));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur inattendue");
    }
  }, [id]);

  useEffect(() => {
    // Initial fetch of the run on mount.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const active = run ? ACTIVE.has(run.status) : false;
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [active, load]);

  return (
    <>
      <Link href="/workflows" className="text-sm text-zinc-500 hover:text-zinc-900">
        ← Workflows
      </Link>
      <div className="mb-6 mt-3 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="truncate text-2xl font-semibold tracking-tight">{run?.workflow ?? "Exécution"}</h1>
          <p className="mt-1 truncate font-mono text-xs text-zinc-500">{id}</p>
        </div>
        <div className="flex items-center gap-3">
          {run && <StatusBadge status={run.status} />}
          <button className={buttonSecondary} onClick={() => void load()}>
            Actualiser
          </button>
        </div>
      </div>

      <ErrorBox error={error} />

      {run && (
        <div className="grid gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
          <Card title="Étapes">
            {run.steps.length === 0 ? (
              <p className="text-sm text-zinc-500">Aucune étape déclarée.</p>
            ) : (
              <ol className="space-y-2">
                {run.steps.map((step, index) => (
                  <li key={`${step.name}-${index}`} className="flex items-center justify-between gap-3 text-sm">
                    <span className="truncate">
                      <span className="mr-2 tabular-nums text-zinc-400">{index + 1}.</span>
                      {step.name}
                    </span>
                    <StatusBadge status={step.status} />
                  </li>
                ))}
              </ol>
            )}
            <dl className="mt-5 space-y-1 border-t border-zinc-100 pt-4 text-xs text-zinc-500">
              <div className="flex justify-between">
                <dt>Créé</dt>
                <dd>{formatDate(run.created_at)}</dd>
              </div>
              <div className="flex justify-between">
                <dt>Mis à jour</dt>
                <dd>{formatDate(run.updated_at)}</dd>
              </div>
            </dl>
          </Card>

          <Card title="Résultat">
            {run.error && <ErrorBox error={run.error} />}
            {active && <p className="text-sm text-zinc-500">Exécution en cours, la page se met à jour toute seule…</p>}
            {!active && run.output === undefined && !run.error && <p className="text-sm text-zinc-500">Pas de résultat.</p>}
            {run.output !== undefined && run.output !== null && (
              <pre className="mt-2 max-h-[32rem] overflow-auto rounded-lg bg-zinc-950 p-4 text-xs text-zinc-100">
                {typeof run.output === "string" ? run.output : JSON.stringify(run.output, null, 2)}
              </pre>
            )}
          </Card>
        </div>
      )}
    </>
  );
}
