"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { ErrorBox, buttonPrimary, buttonSecondary } from "@/components/ui";
import { ApiError, rkjo, type ApprovalRequired, type ChatMessage, type Source } from "@/lib/rkjo-client";

type Turn = ChatMessage & { sources?: Source[] };
type Stored = { conversationId: string | null; turns: Turn[] };

const STORAGE_KEY = "rkjo.assistant.conversation";

function load(): Stored {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (raw) return JSON.parse(raw) as Stored;
  } catch {}
  return { conversationId: null, turns: [] };
}

function save(value: Stored) {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(value));
  } catch {}
}

export default function AssistantPage() {
  const [conversation, setConversation] = useState<Stored>({ conversationId: null, turns: [] });
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [approval, setApproval] = useState<ApprovalRequired | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const autoSent = useRef(false);

  async function send(text: string, base: Stored) {
    const question = text.trim();
    if (!question || sending) return;
    const turns: Turn[] = [...base.turns, { role: "user", content: question }];
    const pending = { ...base, turns };
    setConversation(pending);
    setDraft("");
    setSending(true);
    setError(null);
    setApproval(null);
    try {
      const history = turns.map(({ role, content }) => ({ role, content }));
      const response = await rkjo.chat(history, base.conversationId);
      const next: Stored = {
        conversationId: response.conversation_id ?? base.conversationId,
        turns: [...turns, { role: "assistant", content: response.answer, sources: response.sources ?? [] }],
      };
      setConversation(next);
      save(next);
    } catch (err) {
      if (err instanceof ApiError && err.approval) setApproval(err.approval);
      else setError(err instanceof Error ? err.message : "Erreur inattendue");
      setDraft(question);
      setConversation(base);
    } finally {
      setSending(false);
    }
  }

  useEffect(() => {
    const stored = load();
    // Restoring a per-tab conversation from sessionStorage after mount.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setConversation(stored);
    const q = new URLSearchParams(window.location.search).get("q");
    if (q && !autoSent.current) {
      autoSent.current = true;
      window.history.replaceState(null, "", "/assistant");
      void send(q, stored);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [conversation.turns.length, sending]);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void send(draft, conversation);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void send(draft, conversation);
    }
  }

  function reset() {
    const empty = { conversationId: null, turns: [] };
    setConversation(empty);
    save(empty);
    setError(null);
    setApproval(null);
  }

  return (
    <div className="flex min-h-[calc(100vh-5rem)] flex-col">
      <div className="mb-6 flex items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Assistant</h1>
          <p className="mt-1 text-sm text-zinc-500">Pose une question sur les documents de ton espace.</p>
        </div>
        {conversation.turns.length > 0 && (
          <button type="button" onClick={reset} className={buttonSecondary}>
            Nouvelle conversation
          </button>
        )}
      </div>

      <div className="flex-1 space-y-5 pb-6">
        {conversation.turns.length === 0 && !sending && (
          <div className="rounded-xl border border-dashed border-zinc-300 bg-white p-8 text-center text-sm text-zinc-500">
            Les réponses citent les passages utilisés. Commence par une question précise.
          </div>
        )}
        {conversation.turns.map((turn, index) =>
          turn.role === "user" ? (
            <div key={index} className="flex justify-end">
              <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-zinc-900 px-4 py-3 text-sm text-white">
                {turn.content}
              </div>
            </div>
          ) : (
            <div key={index} className="max-w-[90%]">
              <div className="whitespace-pre-wrap rounded-2xl rounded-bl-md border border-zinc-200 bg-white px-4 py-3 text-sm leading-relaxed">
                {turn.content}
              </div>
              {turn.sources && turn.sources.length > 0 && (
                <details className="mt-2 text-xs text-zinc-500">
                  <summary className="cursor-pointer select-none">
                    {turn.sources.length} source{turn.sources.length > 1 ? "s" : ""}
                  </summary>
                  <ul className="mt-2 space-y-2">
                    {turn.sources.map((source) => (
                      <li key={`${source.document_id}-${source.chunk_id}`} className="rounded-lg border border-zinc-200 bg-white px-3 py-2">
                        <div className="flex flex-wrap items-baseline gap-x-2 text-zinc-700">
                          <span className="font-mono">[{source.citation}]</span>
                          <span className="font-medium">{source.filename || "Document"}</span>
                          {source.page_number ? <span>· page {source.page_number}</span> : null}
                          <span className="text-zinc-400">· pertinence {source.score.toFixed(2)}</span>
                        </div>
                        {source.excerpt ? <p className="mt-1 leading-relaxed text-zinc-600">{source.excerpt}</p> : null}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          ),
        )}
        {sending && (
          <div className="inline-flex items-center gap-2 rounded-2xl border border-zinc-200 bg-white px-4 py-3 text-sm text-zinc-500">
            <span className="h-2 w-2 animate-pulse rounded-full bg-zinc-400" /> Recherche dans tes documents…
          </div>
        )}
        {approval && (
          <div role="status" className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            <p className="font-medium">Validation humaine requise</p>
            <p className="mt-1">
              L&apos;assistant attend une validation avant de continuer. Ta question est conservée : renvoie-la une fois
              l&apos;action validée.
            </p>
            {approval.run_id && (
              <Link href={`/workflows/runs/${encodeURIComponent(approval.run_id)}`} className="mt-2 inline-block font-medium underline">
                Voir l&apos;exécution concernée
              </Link>
            )}
          </div>
        )}
        <ErrorBox error={error} />
        <div ref={bottom} />
      </div>

      <form onSubmit={onSubmit} className="sticky bottom-0 bg-zinc-50 pb-2 pt-2">
        <div className="flex items-end gap-2 rounded-2xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-zinc-900">
          <textarea
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={onKeyDown}
            rows={2}
            placeholder="Écris ta question…"
            title="Entrée pour envoyer, Maj+Entrée pour aller à la ligne"
            className="max-h-48 min-h-[2.5rem] flex-1 resize-y bg-transparent px-2 py-1.5 text-sm outline-none"
            aria-label="Question"
          />
          <button type="submit" disabled={sending || !draft.trim()} className={buttonPrimary}>
            Envoyer
          </button>
        </div>
      </form>
    </div>
  );
}
