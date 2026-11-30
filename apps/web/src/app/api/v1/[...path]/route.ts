/**
 * Backend-for-frontend relay to the public RKJO /v1 API.
 * The browser authenticates with its encrypted session cookie only; the
 * bearer token is attached here and never exposed to client JavaScript.
 * Client-supplied credentials and tenant headers are never forwarded.
 */
import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

import { currentSession } from "@/lib/server/auth";
import { apiBaseUrl } from "@/lib/server/config";
import { isSameOrigin } from "@/lib/server/csrf";
import { clearSession } from "@/lib/server/session";

export const dynamic = "force-dynamic";

const ALLOWED_ROOTS = new Set(["me", "chat", "conversations", "documents", "workflows", "admin", "webhooks"]);
const SEGMENT = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$/;
const MAX_REQUEST_BYTES = 25 * 1024 * 1024;
const MAX_RESPONSE_BYTES = 2 * 1024 * 1024;
const UPLOAD_TIMEOUT_MS = 10 * 60 * 1000;
const SAFE_HEADERS = { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" };

function error(detail: string, status: number) {
  return NextResponse.json({ detail }, { status, headers: SAFE_HEADERS });
}

async function relay(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (!path.length || !ALLOWED_ROOTS.has(path[0]) || !path.every((s) => SEGMENT.test(s) && !/^\.+$/.test(s))) {
    return error("Unknown API route.", 404);
  }
  if (request.method !== "GET" && !isSameOrigin(request)) {
    return error("Cross-origin request refused.", 403);
  }
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > MAX_REQUEST_BYTES) return error("Request too large.", 413);

  const { session, commit } = await currentSession(request);
  if (!session) {
    const response = error("Session expired.", 401);
    clearSession(response);
    return response;
  }

  const headers: Record<string, string> = {
    Authorization: `Bearer ${session.accessToken}`,
    Accept: "application/json",
  };
  const contentType = request.headers.get("content-type");
  if (contentType) headers["Content-Type"] = contentType;
  let body: ArrayBuffer | undefined;
  if (request.method !== "GET" && request.method !== "HEAD") {
    body = await request.arrayBuffer();
    if (body.byteLength > MAX_REQUEST_BYTES) return error("Request too large.", 413);
  }

  const isDocumentUpload = request.method === "POST" && path.length === 1 && path[0] === "documents";
  const target = `${apiBaseUrl()}/v1/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`;
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      redirect: "manual",
      // Large uploads (OCR + embeddings) can take minutes; Railway's edge allows 15.
      signal: AbortSignal.timeout(isDocumentUpload ? UPLOAD_TIMEOUT_MS : 120_000),
    });
  } catch {
    return commit(error("RKJO API unavailable.", 503));
  }
  if (upstream.status >= 300 && upstream.status < 400) return commit(error("Unexpected upstream redirect.", 502));
  if (upstream.status === 204) return commit(new NextResponse(null, { status: 204, headers: SAFE_HEADERS }));
  if (!(upstream.headers.get("content-type") ?? "").includes("application/json")) {
    return commit(error(upstream.status === 404 ? "Not found." : "Invalid upstream response.", upstream.status === 404 ? 404 : 502));
  }
  const text = await upstream.text();
  if (text.length > MAX_RESPONSE_BYTES) return commit(error("Upstream response too large.", 502));
  return commit(
    new NextResponse(text, { status: upstream.status, headers: { ...SAFE_HEADERS, "Content-Type": "application/json" } }),
  );
}

export const GET = relay;
export const POST = relay;
export const PATCH = relay;
export const PUT = relay;
export const DELETE = relay;
