"use client";

import { useCallback, useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";

import { Card, Empty, ErrorBox, PageHeader, buttonPrimary, buttonSecondary, inputClass } from "@/components/ui";
import { formatDate, rkjo, type DocumentItem, type UploadResult } from "@/lib/rkjo-client";

// Must match the API (rkjo_api.rag.SUPPORTED_SUFFIXES); scanned PDFs are OCRed server-side.
const ACCEPT = ".pdf,.txt,.md,.markdown";
const MAX_BYTES = 25 * 1024 * 1024;

export default function DocumentsPage() {
  const [items, setItems] = useState<DocumentItem[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [documentId, setDocumentId] = useState("");
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [result, setResult] = useState<UploadResult | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const loadPage = useCallback(async (from: string | null) => {
    setLoading(true);
    setListError(null);
    try {
      const page = await rkjo.listDocuments(from);
      setItems((current) => (from ? [...current, ...page.items] : page.items));
      setCursor(page.next_cursor ?? null);
    } catch (err) {
      setListError(err instanceof Error ? err.message : "Erreur inattendue");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Initial fetch of the document list on mount.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadPage(null);
  }, [loadPage]);

  function pick(selected: File | null | undefined) {
    setResult(null);
    setUploadError(null);
    if (selected && selected.size > MAX_BYTES) {
      setUploadError("Fichier trop volumineux (25 Mo maximum).");
      setFile(null);
      return;
    }
    setFile(selected ?? null);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    pick(event.dataTransfer.files?.[0]);
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!file) return setUploadError("Choisis un fichier.");
    setUploading(true);
    setUploadError(null);
    try {
      const uploaded = await rkjo.uploadDocument(file, documentId);
      setResult(uploaded);
      setFile(null);
      setDocumentId("");
      if (input.current) input.current.value = "";
      await loadPage(null);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Erreur inattendue");
    } finally {
      setUploading(false);
    }
  }

  return (
    <>
      <PageHeader title="Documents" subtitle="Les documents importés alimentent les réponses de l'assistant." />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <Card title="Bibliothèque" actions={<button className={buttonSecondary} onClick={() => loadPage(null)} disabled={loading}>Actualiser</button>}>
          <ErrorBox error={listError} />
          {!listError && !loading && items.length === 0 && <Empty>Aucun document pour l&apos;instant.</Empty>}
          {items.length > 0 && (
            <div className="-mx-5 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-zinc-200 text-xs uppercase tracking-wide text-zinc-500">
                  <tr>
                    <th className="px-5 py-2 font-medium">Document</th>
                    <th className="px-3 py-2 font-medium">Extraits</th>
                    <th className="px-5 py-2 font-medium">Importé</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100">
                  {items.map((doc) => (
                    <tr key={doc.document_id}>
                      <td className="px-5 py-2.5">
                        <div className="font-medium text-zinc-900">{doc.filename ?? doc.document_id}</div>
                        <div className="font-mono text-xs text-zinc-500">{doc.document_id}</div>
                      </td>
                      <td className="px-3 py-2.5 tabular-nums">{doc.chunk_count}</td>
                      <td className="whitespace-nowrap px-5 py-2.5 text-zinc-500">{formatDate(doc.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {loading && <p className="mt-3 text-sm text-zinc-500">Chargement…</p>}
          {cursor && !loading && (
            <button className={`${buttonSecondary} mt-4`} onClick={() => loadPage(cursor)}>
              Voir plus
            </button>
          )}
        </Card>

        <Card title="Importer">
          <form onSubmit={onSubmit} className="space-y-4">
            <label
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
              className={`flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed px-4 py-8 text-center text-sm ${
                dragging ? "border-zinc-900 bg-zinc-50" : "border-zinc-300"
              }`}
            >
              <span className="font-medium text-zinc-900">{file ? file.name : "Dépose un fichier ici"}</span>
              <span className="mt-1 text-xs text-zinc-500">
                {file ? `${(file.size / 1024).toFixed(0)} Ko` : "ou clique pour choisir · PDF, texte, Markdown · 25 Mo max"}
              </span>
              <input ref={input} type="file" accept={ACCEPT} className="sr-only" onChange={(event) => pick(event.target.files?.[0])} />
            </label>
            <div>
              <label htmlFor="document-id" className="mb-1 block text-xs font-medium text-zinc-700">
                Identifiant (facultatif)
              </label>
              <input
                id="document-id"
                value={documentId}
                onChange={(event) => setDocumentId(event.target.value)}
                placeholder="ex : contrat-2026-001"
                className={inputClass}
              />
              <p className="mt-1 text-xs text-zinc-500">Réutiliser un identifiant crée une nouvelle version.</p>
            </div>
            <button type="submit" disabled={uploading || !file} className={`${buttonPrimary} w-full`}>
              {uploading ? "Import en cours…" : "Importer"}
            </button>
            <ErrorBox error={uploadError} />
            {result && (
              <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
                {result.duplicate ? "Déjà présent : " : "Indexé : "}
                <span className="font-mono">{result.document_id}</span> · {result.chunk_count} extraits
              </div>
            )}
          </form>
        </Card>
      </div>
    </>
  );
}
