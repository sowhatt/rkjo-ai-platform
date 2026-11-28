/**
 * TypeScript client for the RKJO public API (/v1).
 *
 *   import { Rkjo } from "@rkjo/sdk";
 *   const rkjo = new Rkjo({ apiKey: process.env.RKJO_API_KEY!, baseUrl: "https://rkjo.example" });
 *   const { answer, sources } = await rkjo.ask("Quels sont nos délais ?");
 *
 * Runs on Node >= 18, Deno, Bun, edge runtimes and browsers (fetch + FormData).
 * Never ship an application key to a browser: call RKJO from your server.
 */

export { verifyWebhook, InvalidSignatureError } from "./webhooks.js";
export type { WebhookEvent } from "./webhooks.js";

export type Role = "viewer" | "operator" | "admin";
export type RunStatus = "pending" | "running" | "completed" | "failed" | "cancelled";
export type EventType =
  | "workflow.run.completed"
  | "workflow.run.failed"
  | "workflow.run.cancelled"
  | "document.ingested"
  | "webhook.test";

export interface Me { subject: string | null; tenant_id: string | null; role: Role; app_id: string | null }
export interface ChatMessage { role: "system" | "user" | "assistant"; content: string }
export interface Source { citation: number; document_id: string; chunk_id: string; score: number; page_number?: number | null }
export interface Answer {
  conversation_id: string;
  answer: string;
  sources: Source[];
  tool_calls: Record<string, unknown>[];
  usage: Record<string, unknown> | null;
}
export interface AskOptions { limit?: number; filters?: Record<string, unknown>; conversationId?: string }
export interface Document { document_id: string; filename: string | null; content_hash: string | null; chunk_count: number; created_at: string }
export interface IngestedDocument { document_id: string; content_hash: string; chunk_count: number; duplicate: boolean }
export interface Page<T> { items: T[]; next_cursor: string | null }
export interface WorkflowStep {
  step_id: string; name: string; agent_name?: string | null; capability_name?: string | null;
  description?: string | null; position?: number; input_mapping?: Record<string, unknown>; metadata?: Record<string, unknown>;
}
export interface Workflow { name: string; description: string | null; version: string; steps: WorkflowStep[]; updated_at: string }
export interface Run {
  id: string; workflow: string; status: RunStatus; created_at: string | null; updated_at: string | null;
  steps: { name: string | null; status: string | null }[]; error?: string | null; output?: unknown;
}
export interface Webhook { webhook_id: string; url: string; events: EventType[]; app_id: string | null; created_at: string }
export interface CreatedWebhook extends Webhook { secret: string }
export interface ApiKey { key_id: string; prefix: string; role: Role; created_at: string; last_used_at?: string | null; revoked_at?: string | null }
export interface CreatedKey extends ApiKey { secret: string }
export interface App { app_id: string; name: string; tenant_id: string; created_at: string; keys: ApiKey[] }

export class RkjoError extends Error {
  constructor(public readonly status: number, public readonly detail: unknown) {
    super(`HTTP ${status}: ${typeof detail === "object" && detail && "message" in detail ? (detail as { message: string }).message : String(detail)}`);
    this.name = "RkjoError";
  }
  /** Set when an agent waits for a human approval (HTTP 409). */
  get approval(): { run_id: string | null; approval_id: string } | null {
    const d = this.detail as Record<string, unknown> | null;
    return this.status === 409 && d && d.code === "approval_required"
      ? { run_id: (d.run_id as string) ?? null, approval_id: d.approval_id as string }
      : null;
  }
}

export class RunFailedError extends Error {
  constructor(public readonly run: Run) {
    super(`Run ${run.id} ended ${run.status}: ${run.error ?? ""}`);
    this.name = "RunFailedError";
  }
}

export interface RkjoOptions {
  apiKey: string;
  baseUrl?: string;
  /** Custom fetch (tests, proxies). Defaults to globalThis.fetch. */
  fetch?: typeof fetch;
  /** Retries for GET requests on 429/502/503/504. Default 2. */
  maxRetries?: number;
  timeoutMs?: number;
}

const TERMINAL: RunStatus[] = ["completed", "failed", "cancelled"];
const RETRYABLE = new Set([429, 502, 503, 504]);
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export class Rkjo {
  private readonly apiKey: string;
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly maxRetries: number;
  private readonly timeoutMs: number;

  constructor(options: RkjoOptions) {
    if (!options?.apiKey) throw new Error("apiKey is required");
    this.apiKey = options.apiKey;
    this.baseUrl = (options.baseUrl ?? "http://localhost:8000").replace(/\/+$/, "");
    this.fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);
    this.maxRetries = options.maxRetries ?? 2;
    this.timeoutMs = options.timeoutMs ?? 60_000;
  }

  private async request<T>(method: string, path: string, init: { json?: unknown; body?: BodyInit; query?: Record<string, string | number | undefined> } = {}): Promise<T> {
    const url = new URL(`${this.baseUrl}/v1${path}`);
    for (const [k, v] of Object.entries(init.query ?? {})) if (v !== undefined) url.searchParams.set(k, String(v));
    const headers: Record<string, string> = { "X-API-Key": this.apiKey };
    let body = init.body;
    if (init.json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(init.json);
    }
    const attempts = method === "GET" ? this.maxRetries + 1 : 1;
    let response: Response | undefined;
    for (let attempt = 0; attempt < attempts; attempt++) {
      response = await this.fetchImpl(url.toString(), { method, headers, body, signal: AbortSignal.timeout(this.timeoutMs) });
      if (!RETRYABLE.has(response.status) || attempt === attempts - 1) break;
      await sleep(Math.min(500 * 2 ** attempt, 8000));
    }
    const res = response!;
    if (!res.ok) {
      let detail: unknown = await res.text();
      try { detail = (JSON.parse(detail as string) as { detail: unknown }).detail; } catch { /* plain text */ }
      throw new RkjoError(res.status, detail);
    }
    if (res.status === 204) return undefined as T;
    const text = await res.text();
    return (text ? JSON.parse(text) : undefined) as T;
  }

  me(): Promise<Me> { return this.request("GET", "/me"); }

  ask(question: string, options: AskOptions = {}): Promise<Answer> {
    return this.request("POST", "/ask", { json: { question, limit: options.limit ?? 5, filters: options.filters ?? {}, ...(options.conversationId ? { conversation_id: options.conversationId } : {}) } });
  }

  chat(messages: ChatMessage[], options: AskOptions = {}): Promise<Answer> {
    return this.request("POST", "/chat", { json: { messages, limit: options.limit ?? 5, filters: options.filters ?? {}, ...(options.conversationId ? { conversation_id: options.conversationId } : {}) } });
  }

  uploadDocument(file: Blob | ArrayBuffer | Uint8Array | string, options: { filename?: string; documentId?: string; metadata?: Record<string, unknown> } = {}): Promise<IngestedDocument> {
    const blob = file instanceof Blob ? file : new Blob([file as BlobPart]);
    const form = new FormData();
    form.append("file", blob, options.filename ?? ((file as File).name || "document"));
    if (options.documentId) form.append("document_id", options.documentId);
    if (options.metadata) form.append("metadata", JSON.stringify(options.metadata));
    return this.request("POST", "/documents", { body: form });
  }

  listDocuments(options: { limit?: number; cursor?: string } = {}): Promise<Page<Document>> {
    return this.request("GET", "/documents", { query: { limit: options.limit, cursor: options.cursor } });
  }

  async *iterDocuments(pageSize = 100): AsyncGenerator<Document> {
    let cursor: string | undefined;
    do {
      const page = await this.listDocuments({ limit: pageSize, cursor });
      yield* page.items;
      cursor = page.next_cursor ?? undefined;
    } while (cursor);
  }

  deleteDocument(documentId: string): Promise<{ document_id: string; deleted_chunk_count: number }> {
    return this.request("DELETE", `/documents/${encodeURIComponent(documentId)}`);
  }

  async listWorkflows(): Promise<Workflow[]> { return (await this.request<{ items: Workflow[] }>("GET", "/workflows")).items; }

  /** Start a run. With `wait: true`, poll until it ends (prefer webhooks on servers). */
  async runWorkflow(workflow: string, input: Record<string, unknown> = {}, options: { metadata?: Record<string, unknown>; wait?: boolean; timeoutMs?: number; pollIntervalMs?: number } = {}): Promise<Run> {
    const run = await this.request<Run>("POST", "/workflows/runs", { json: { workflow, input, metadata: options.metadata ?? {} } });
    return options.wait ? this.waitForRun(run.id, options) : run;
  }

  getRun(runId: string): Promise<Run> { return this.request("GET", `/workflows/runs/${encodeURIComponent(runId)}`); }

  listRuns(options: { workflow?: string; limit?: number; cursor?: string } = {}): Promise<Page<Run>> {
    return this.request("GET", "/workflows/runs", { query: { workflow: options.workflow, limit: options.limit, cursor: options.cursor } });
  }

  async waitForRun(runId: string, options: { timeoutMs?: number; pollIntervalMs?: number; raiseOnFailure?: boolean } = {}): Promise<Run> {
    const deadline = Date.now() + (options.timeoutMs ?? 300_000);
    for (;;) {
      const run = await this.getRun(runId);
      if (TERMINAL.includes(run.status)) {
        if ((options.raiseOnFailure ?? true) && run.status !== "completed") throw new RunFailedError(run);
        return run;
      }
      if (Date.now() >= deadline) throw new Error(`Run ${runId} still ${run.status} after timeout`);
      await sleep(options.pollIntervalMs ?? 2000);
    }
  }

  /** The returned `secret` is shown only once: store it to verify deliveries. */
  createWebhook(url: string, events: EventType[]): Promise<CreatedWebhook> { return this.request("POST", "/webhooks", { json: { url, events } }); }
  async listWebhooks(): Promise<Webhook[]> { return (await this.request<{ items: Webhook[] }>("GET", "/webhooks")).items; }
  deleteWebhook(webhookId: string): Promise<void> { return this.request("DELETE", `/webhooks/${encodeURIComponent(webhookId)}`); }
  async testWebhook(webhookId: string): Promise<string> { return (await this.request<{ event_id: string }>("POST", `/webhooks/${encodeURIComponent(webhookId)}/test`)).event_id; }

  readonly admin = {
    listApps: async (): Promise<App[]> => (await this.request<{ items: App[] }>("GET", "/admin/apps")).items,
    createApp: (name: string, tenantId?: string): Promise<App> => this.request("POST", "/admin/apps", { json: { name, ...(tenantId ? { tenant_id: tenantId } : {}) } }),
    getApp: (appId: string): Promise<App> => this.request("GET", `/admin/apps/${encodeURIComponent(appId)}`),
    /** The returned `secret` is the key; it is shown only once. */
    createKey: (appId: string, role: Role = "viewer"): Promise<CreatedKey> => this.request("POST", `/admin/apps/${encodeURIComponent(appId)}/keys`, { json: { role } }),
    revokeKey: (appId: string, keyId: string): Promise<void> => this.request("DELETE", `/admin/apps/${encodeURIComponent(appId)}/keys/${encodeURIComponent(keyId)}`),
    putWorkflow: (name: string, steps: WorkflowStep[], options: { description?: string; version?: string } = {}): Promise<Workflow> =>
      this.request("PUT", `/admin/workflows/${encodeURIComponent(name)}`, { json: { steps, description: options.description ?? null, version: options.version ?? "1.0.0" } }),
    deleteWorkflow: (name: string): Promise<void> => this.request("DELETE", `/admin/workflows/${encodeURIComponent(name)}`),
  };
}
