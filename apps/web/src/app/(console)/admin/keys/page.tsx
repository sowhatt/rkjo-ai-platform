"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { useSession } from "@/components/AppShell";
import { Card, Empty, ErrorBox, PageHeader, buttonPrimary, buttonSecondary, inputClass } from "@/components/ui";
import { formatDate, rkjo, type AppItem, type IssuedKey } from "@/lib/rkjo-client";

const ROLES = [
  { value: "viewer", label: "Lecture (viewer)" },
  { value: "operator", label: "Opérateur (operator)" },
  { value: "admin", label: "Administrateur (admin)" },
];

export default function AdminKeysPage() {
  const session = useSession();
  const [apps, setApps] = useState<AppItem[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [tenantId, setTenantId] = useState("");
  const [creating, setCreating] = useState(false);

  const [roleFor, setRoleFor] = useState<Record<string, string>>({});
  const [issued, setIssued] = useState<(IssuedKey & { appName: string }) | null>(null);
  const [copied, setCopied] = useState(false);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const page = await rkjo.listApps();
      setApps(page.items);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur inattendue");
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    // Initial fetch of the app list on mount.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    setCreating(true);
    setError(null);
    try {
      await rkjo.createApp(name.trim(), tenantId);
      setName("");
      setTenantId("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur inattendue");
    } finally {
      setCreating(false);
    }
  }

  async function onIssue(app: AppItem) {
    setBusy(app.app_id);
    setError(null);
    setCopied(false);
    try {
      const key = await rkjo.issueKey(app.app_id, roleFor[app.app_id] ?? "operator");
      setIssued({ ...key, appName: app.name });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur inattendue");
    } finally {
      setBusy(null);
    }
  }

  async function onRevoke(appId: string, keyId: string) {
    if (confirming !== keyId) return setConfirming(keyId);
    setConfirming(null);
    setBusy(keyId);
    setError(null);
    try {
      await rkjo.revokeKey(appId, keyId);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur inattendue");
    } finally {
      setBusy(null);
    }
  }

  async function copySecret() {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(issued.secret);
      setCopied(true);
    } catch {}
  }

  if (session && session.role !== "admin") {
    return (
      <>
        <PageHeader title="Apps & clés API" />
        <Empty>Cette page est réservée aux administrateurs.</Empty>
      </>
    );
  }

  return (
    <>
      <PageHeader
        title="Apps & clés API"
        subtitle="Chaque application cliente (LexIA, rkjo-campus…) reçoit ses propres clés, révocables à tout moment."
      />

      {issued && (
        <div className="mb-6 rounded-xl border border-amber-300 bg-amber-50 p-5">
          <p className="text-sm font-semibold text-amber-900">Nouvelle clé pour {issued.appName}</p>
          <p className="mt-1 text-sm text-amber-800">
            Copie-la maintenant : elle ne sera plus jamais affichée. Envoie-la en en-tête <code>X-API-Key</code>.
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 break-all rounded-lg border border-amber-200 bg-white px-3 py-2 font-mono text-xs text-zinc-900">
              {issued.secret}
            </code>
            <button className={buttonSecondary} onClick={() => void copySecret()}>
              {copied ? "Copiée ✓" : "Copier"}
            </button>
            <button className={buttonSecondary} onClick={() => setIssued(null)}>
              J&apos;ai copié la clé
            </button>
          </div>
        </div>
      )}

      <div className="mb-6">
        <ErrorBox error={error} />
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="space-y-4">
          {loaded && apps.length === 0 && !error && <Empty>Aucune application. Crée la première à droite.</Empty>}
          {apps.map((app) => {
            const active = app.keys.filter((k) => !k.revoked_at);
            const revoked = app.keys.filter((k) => k.revoked_at);
            return (
              <Card key={app.app_id}>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h2 className="font-semibold text-zinc-900">{app.name}</h2>
                    <p className="font-mono text-xs text-zinc-500">
                      {app.app_id}
                      {app.tenant_id ? ` · tenant ${app.tenant_id}` : ""}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <select
                      aria-label={`Rôle de la nouvelle clé pour ${app.name}`}
                      value={roleFor[app.app_id] ?? "operator"}
                      onChange={(e) => setRoleFor((r) => ({ ...r, [app.app_id]: e.target.value }))}
                      className={`${inputClass} w-auto py-1.5`}
                    >
                      {ROLES.map((r) => (
                        <option key={r.value} value={r.value}>
                          {r.label}
                        </option>
                      ))}
                    </select>
                    <button className={buttonPrimary} disabled={busy === app.app_id} onClick={() => void onIssue(app)}>
                      Nouvelle clé
                    </button>
                  </div>
                </div>

                {active.length === 0 ? (
                  <p className="mt-4 text-sm text-zinc-500">Aucune clé active.</p>
                ) : (
                  <div className="-mx-5 mt-4 overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead className="border-y border-zinc-100 text-xs uppercase tracking-wide text-zinc-500">
                        <tr>
                          <th className="px-5 py-2 font-medium">Clé</th>
                          <th className="px-3 py-2 font-medium">Rôle</th>
                          <th className="px-3 py-2 font-medium">Créée</th>
                          <th className="px-3 py-2 font-medium">Dernier usage</th>
                          <th className="px-5 py-2" />
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-zinc-100">
                        {active.map((key) => (
                          <tr key={key.key_id}>
                            <td className="px-5 py-2 font-mono text-xs">{key.prefix}…</td>
                            <td className="px-3 py-2">{key.role}</td>
                            <td className="whitespace-nowrap px-3 py-2 text-zinc-500">{formatDate(key.created_at)}</td>
                            <td className="whitespace-nowrap px-3 py-2 text-zinc-500">{formatDate(key.last_used_at)}</td>
                            <td className="px-5 py-2 text-right">
                              <button
                                className={`text-xs font-medium ${confirming === key.key_id ? "text-red-700" : "text-zinc-600 hover:text-red-700"}`}
                                disabled={busy === key.key_id}
                                onClick={() => void onRevoke(app.app_id, key.key_id)}
                                onBlur={() => setConfirming((c) => (c === key.key_id ? null : c))}
                              >
                                {confirming === key.key_id ? "Confirmer la révocation" : "Révoquer"}
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {revoked.length > 0 && (
                  <p className="mt-3 text-xs text-zinc-400">
                    {revoked.length} clé{revoked.length > 1 ? "s" : ""} révoquée{revoked.length > 1 ? "s" : ""}
                  </p>
                )}
              </Card>
            );
          })}
        </div>

        <Card title="Nouvelle application">
          <form onSubmit={onCreate} className="space-y-3">
            <div>
              <label htmlFor="app-name" className="mb-1 block text-xs font-medium text-zinc-700">
                Nom
              </label>
              <input id="app-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="ex : LexIA notaire" className={inputClass} />
            </div>
            <div>
              <label htmlFor="tenant" className="mb-1 block text-xs font-medium text-zinc-700">
                Tenant (facultatif)
              </label>
              <input id="tenant" value={tenantId} onChange={(e) => setTenantId(e.target.value)} placeholder="vide = tenant dédié" className={inputClass} />
            </div>
            <button type="submit" disabled={creating || !name.trim()} className={`${buttonPrimary} w-full`}>
              {creating ? "Création…" : "Créer"}
            </button>
          </form>
        </Card>
      </div>
    </>
  );
}
