import { test } from "node:test";
import assert from "node:assert/strict";
import { Rkjo, RkjoError, RunFailedError, verifyWebhook, InvalidSignatureError } from "../dist/index.js";

function mockFetch(routes) {
  const calls = [];
  const fetch = async (url, init) => {
    const u = new URL(url);
    calls.push({ method: init.method, path: u.pathname, search: u.search, headers: init.headers, body: init.body });
    const handler = routes[`${init.method} ${u.pathname}`];
    if (!handler) return new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 });
    const [status, payload] = typeof handler === "function" ? handler(calls.length) : handler;
    return new Response(payload === undefined ? null : JSON.stringify(payload), { status });
  };
  return { fetch, calls };
}

test("ask sends the key and returns the answer", async () => {
  const { fetch, calls } = mockFetch({ "POST /v1/ask": [200, { conversation_id: "c", answer: "ok", sources: [], tool_calls: [], usage: null }] });
  const rkjo = new Rkjo({ apiKey: "rk_x", baseUrl: "https://rkjo.test/", fetch });
  const answer = await rkjo.ask("hello", { limit: 3 });
  assert.equal(answer.answer, "ok");
  assert.equal(calls[0].headers["X-API-Key"], "rk_x");
  assert.deepEqual(JSON.parse(calls[0].body), { question: "hello", limit: 3, filters: {} });
});

test("uploadDocument sends multipart with metadata", async () => {
  const { fetch, calls } = mockFetch({ "POST /v1/documents": [201, { document_id: "d", content_hash: "h", chunk_count: 1, duplicate: false }] });
  const rkjo = new Rkjo({ apiKey: "rk_x", fetch });
  const doc = await rkjo.uploadDocument("hello", { filename: "a.txt", metadata: { lang: "fr" } });
  assert.equal(doc.document_id, "d");
  assert.ok(calls[0].body instanceof FormData);
  assert.equal(calls[0].body.get("metadata"), '{"lang":"fr"}');
  assert.equal(calls[0].body.get("file").name, "a.txt");
});

test("runWorkflow with wait polls until completion", async () => {
  const { fetch } = mockFetch({
    "POST /v1/workflows/runs": [202, { id: "r1", workflow: "w", status: "running", steps: [] }],
    "GET /v1/workflows/runs/r1": (n) => [200, { id: "r1", workflow: "w", status: n > 2 ? "completed" : "running", steps: [], output: { ok: 1 } }],
  });
  const rkjo = new Rkjo({ apiKey: "rk_x", fetch });
  const run = await rkjo.runWorkflow("w", {}, { wait: true, pollIntervalMs: 1 });
  assert.equal(run.status, "completed");
  assert.deepEqual(run.output, { ok: 1 });
});

test("failed run raises RunFailedError", async () => {
  const { fetch } = mockFetch({ "GET /v1/workflows/runs/r2": [200, { id: "r2", workflow: "w", status: "failed", steps: [], error: "boom" }] });
  await assert.rejects(new Rkjo({ apiKey: "rk_x", fetch }).waitForRun("r2"), RunFailedError);
});

test("errors carry status, detail and approval", async () => {
  const { fetch } = mockFetch({ "POST /v1/ask": [409, { detail: { code: "approval_required", approval_id: "a1", run_id: "r1", message: "wait" } }] });
  const error = await new Rkjo({ apiKey: "rk_x", fetch }).ask("q").catch((e) => e);
  assert.ok(error instanceof RkjoError);
  assert.equal(error.status, 409);
  assert.deepEqual(error.approval, { run_id: "r1", approval_id: "a1" });
});

test("GET retries on 503", async () => {
  const { fetch, calls } = mockFetch({ "GET /v1/me": (n) => (n === 1 ? [503, { detail: "x" }] : [200, { role: "viewer" }]) });
  const me = await new Rkjo({ apiKey: "rk_x", fetch }).me();
  assert.equal(me.role, "viewer");
  assert.equal(calls.length, 2);
});

test("verifyWebhook matches the server signature (shared vector)", async () => {
  const body = '{"id":"evt_1","type":"webhook.test"}';
  const headers = new Headers({ "X-Rkjo-Timestamp": "1700000000", "X-Rkjo-Signature": "v1=684fbc8999ff13aa332102c10e23ad56af8cb3b34c5d3bcba8bf53317e5f6c33" });
  const event = await verifyWebhook("whsec_test", body, headers, { now: 1700000010 });
  assert.equal(event.type, "webhook.test");
  await assert.rejects(verifyWebhook("whsec_other", body, headers, { now: 1700000010 }), InvalidSignatureError);
  await assert.rejects(verifyWebhook("whsec_test", body, headers), InvalidSignatureError);
});
