"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { useSession } from "@/components/AppShell";
import { Card, Empty, StatusBadge, buttonPrimary, inputClass } from "@/components/ui";
import { formatDate, rkjo, type DocumentItem, type WorkflowRun } from "@/lib/rkjo-client";

export default function TodayPage() {
  const router = useRouter();
  const session = useSession();
  const [question, setQuestion] = useState("");
  const [runs, setRuns] = useState<WorkflowRun[] | null>(null);
  const [docs, setDocs] = useState<DocumentItem[] | null>(null);

  useEffect(() => {
    rkjo.listRuns(null, 5).then((p) => setRuns(p.items)).catch(() => setRuns([]));
    rkjo.listDocuments(null, 5).then((p) => setDocs(p.items)).catch(() => setDocs([]));
  }, []);

  function ask(event: FormEvent) {
    event.preventDefault();
    if (question.trim()) router.push(`/assistant?q=${encodeURIComponent(question.trim())}`);
  }

  const firstName = session?.user.name?.split(" ")[0];

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">{firstName ? `Bonjour ${firstName}` : "Bonjour"}</h1>
      <p className="mt-1 text-sm text-zinc-500">Que veux-tu faire aujourd&apos;hui ?</p>

      <form onSubmit={ask} className="mt-6 flex gap-2">
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Pose une question à l'assistant…"
          className={`${inputClass} py-3`}
          aria-label="Question"
        />
        <button type="submit" className={buttonPrimary} disabled={!question.trim()}>
          Demander
        </button>
      </form>

      <div className="mt-8 grid gap-6 md:grid-cols-2">
        <Card title="Dernières exécutions" actions={<Link href="/workflows" className="text-xs text-zinc-500 hover:text-zinc-900">Tout voir →</Link>}>
          {runs === null && <p className="text-sm text-zinc-500">Chargement…</p>}
          {runs?.length === 0 && <Empty>Aucune exécution récente.</Empty>}
          <ul className="-mx-5 divide-y divide-zinc-100">
            {runs?.map((run) => (
              <li key={run.id}>
                <Link href={`/workflows/runs/${encodeURIComponent(run.id)}`} className="flex items-center justify-between gap-3 px-5 py-2.5 hover:bg-zinc-50">
                  <span className="min-w-0">
                    <span className="block truncate text-sm font-medium">{run.workflow}</span>
                    <span className="text-xs text-zinc-500">{formatDate(run.created_at)}</span>
                  </span>
                  <StatusBadge status={run.status} />
                </Link>
              </li>
            ))}
          </ul>
        </Card>

        <Card title="Derniers documents" actions={<Link href="/documents" className="text-xs text-zinc-500 hover:text-zinc-900">Importer →</Link>}>
          {docs === null && <p className="text-sm text-zinc-500">Chargement…</p>}
          {docs?.length === 0 && <Empty>Aucun document importé.</Empty>}
          <ul className="-mx-5 divide-y divide-zinc-100">
            {docs?.map((doc) => (
              <li key={doc.document_id} className="flex items-center justify-between gap-3 px-5 py-2.5">
                <span className="min-w-0 truncate text-sm">{doc.filename ?? doc.document_id}</span>
                <span className="shrink-0 text-xs text-zinc-500">{formatDate(doc.created_at)}</span>
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </>
  );
}
