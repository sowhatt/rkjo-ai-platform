/**
 * Browser client for the RKJO /v1 API, through the console's BFF (/api/v1).
 * The session cookie authenticates; no token is ever handled here.
 * Contract agreed with the public API thread; OpenAPI at /v1/openapi.json.
 */

export type ChatRole = "user" | "assistant";
export type ChatMessage = { role: ChatRole; content: string };
export type Source = {
  citation: number;
  document_id: string;
  chunk_id: string;
  score: number;
  page_number?: number | null;
  filename?: string | null;
  excerpt?: string | null;
};
export type ChatResponse = { conversation_id: string; answer: string; sources: Source[] };

export type DocumentItem = {
  document_id: string;
  filename: string | null;
  content_hash: string;
  chunk_count: number;
  created_at: string;
};
export type UploadResult = { document_id: string; content_hash: string; chunk_count: number; duplicate: boolean };

export type WorkflowTemplate = { name: string; description?: string | null; steps?: unknown[] };
export type RunStatus = "pending" | "running" | "completed" | "failed" | "cancelled";
export type WorkflowRun = {
  id: string;
  workflow: string;
  status: RunStatus;
  created_at: string;
  updated_at: string;
  steps: { name: string; status: string }[];
  output?: unknown;
  error?: string | null;
};

export type ApiKey = {
  key_id: string;
  prefix: string;
  role: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
};
export type AppItem = { app_id: string; name: string; tenant_id?: string; created_at: string; keys: ApiKey[] };
export type IssuedKey = { key_id: string; secret: string; prefix: string };

export type Page<T> = { items: T[]; next_cursor?: string | null };

export type SessionInfo = {
  authenticated: true;
  user: { sub: string; name: string | null; email: string | null };
  role: string | null;
  tenant_id: string | null;
  expires_at: number;
};

export type ApprovalRequired = { code: "approval_required"; message: string; run_id: string | null; approval_id: string };

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly detail: unknown = null,
  ) {
    super(message);
  }

  /** The agent harness paused and waits for a human approval (409). */
  get approval(): ApprovalRequired | null {
    const d = this.detail as Partial<ApprovalRequired> | null;
    return this.status === 409 && d && typeof d === "object" && d.code === "approval_required"
      ? (d as ApprovalRequired)
      : null;
  }
}

function toLogin() {
  const here = window.location.pathname + window.location.search;
  // Full navigation on purpose: login goes through a server redirect to the IdP.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`/login?returnTo=${encodeURIComponent(here)}`);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, { ...init, cache: "no-store", credentials: "same-origin" });
  if (response.status === 401) {
    toLogin();
    throw new ApiError("Session expirée, reconnexion…", 401);
  }
  if (response.status === 204) return undefined as T;
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {}
  if (!response.ok) {
    const detail = (body as { detail?: unknown } | null)?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((d) => (d as { msg?: string }).msg ?? "").filter(Boolean).join(" ; ")
          : detail && typeof detail === "object" && typeof (detail as { message?: unknown }).message === "string"
            ? (detail as { message: string }).message
            : `Erreur ${response.status}`;
    throw new ApiError(message || `Erreur ${response.status}`, response.status, detail);
  }
  return body as T;
}

const json = (method: string, data: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});

const qs = (params: Record<string, string | number | null | undefined>) => {
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") search.set(k, String(v));
  const s = search.toString();
  return s ? `?${s}` : "";
};

export const rkjo = {
  session: () => request<SessionInfo>("/api/session"),

  chat: (messages: ChatMessage[], conversationId?: string | null) =>
    request<ChatResponse>("/api/v1/chat", json("POST", { messages, conversation_id: conversationId ?? undefined })),

  listDocuments: (cursor?: string | null, limit = 25) =>
    request<Page<DocumentItem>>(`/api/v1/documents${qs({ limit, cursor })}`),
  uploadDocument: (file: File, documentId?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (documentId?.trim()) form.append("document_id", documentId.trim());
    form.append("metadata", JSON.stringify({ source: "rkjo-web-console" }));
    return request<UploadResult>("/api/v1/documents", { method: "POST", body: form });
  },

  listWorkflows: () => request<Page<WorkflowTemplate>>("/api/v1/workflows"),
  listRuns: (cursor?: string | null, limit = 20) =>
    request<Page<WorkflowRun>>(`/api/v1/workflows/runs${qs({ limit, cursor })}`),
  startRun: (workflow: string, input: Record<string, unknown>) =>
    request<WorkflowRun>("/api/v1/workflows/runs", json("POST", { workflow, input })),
  getRun: (id: string) => request<WorkflowRun>(`/api/v1/workflows/runs/${encodeURIComponent(id)}`),

  listApps: () => request<Page<AppItem>>("/api/v1/admin/apps"),
  createApp: (name: string, tenantId?: string) =>
    request<AppItem>("/api/v1/admin/apps", json("POST", { name, tenant_id: tenantId?.trim() || undefined })),
  issueKey: (appId: string, role: string) =>
    request<IssuedKey>(`/api/v1/admin/apps/${encodeURIComponent(appId)}/keys`, json("POST", { role })),
  revokeKey: (appId: string, keyId: string) =>
    request<void>(`/api/v1/admin/apps/${encodeURIComponent(appId)}/keys/${encodeURIComponent(keyId)}`, {
      method: "DELETE",
    }),
};

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
}
