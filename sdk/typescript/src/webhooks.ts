/**
 * Verify an RKJO webhook delivery (Web Crypto: Node >= 18, Deno, Bun, edge).
 *
 *   const event = await verifyWebhook(secret, rawBody, request.headers);
 *
 * Pass the raw request body: re-serialized JSON will not match the signature.
 */

export interface WebhookEvent<T = Record<string, unknown>> {
  id: string;
  type: string;
  created_at: string;
  tenant_id: string;
  data: T;
}

export class InvalidSignatureError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "InvalidSignatureError";
  }
}

type HeaderSource = Headers | Record<string, string | string[] | undefined>;

function header(headers: HeaderSource, name: string): string | undefined {
  if (typeof (headers as Headers).get === "function") return (headers as Headers).get(name) ?? undefined;
  for (const [key, value] of Object.entries(headers)) {
    if (key.toLowerCase() === name.toLowerCase()) return Array.isArray(value) ? value[0] : value;
  }
  return undefined;
}

function timingSafeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export async function computeSignature(secret: string, timestamp: number, body: Uint8Array): Promise<string> {
  const encoder = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const prefix = encoder.encode(`${timestamp}.`);
  const message = new Uint8Array(prefix.length + body.length);
  message.set(prefix);
  message.set(body, prefix.length);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, message));
  return "v1=" + Array.from(mac, (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function verifyWebhook<T = Record<string, unknown>>(
  secret: string,
  body: string | Uint8Array | ArrayBuffer,
  headers: HeaderSource,
  options: { toleranceSeconds?: number; now?: number } = {},
): Promise<WebhookEvent<T>> {
  const raw = typeof body === "string" ? new TextEncoder().encode(body) : body instanceof Uint8Array ? body : new Uint8Array(body);
  const timestamp = Number.parseInt(header(headers, "X-Rkjo-Timestamp") ?? "", 10);
  if (!Number.isFinite(timestamp)) throw new InvalidSignatureError("Missing or invalid X-Rkjo-Timestamp.");
  const now = options.now ?? Date.now() / 1000;
  if (Math.abs(now - timestamp) > (options.toleranceSeconds ?? 300)) throw new InvalidSignatureError("Webhook timestamp outside the tolerance window.");
  const expected = await computeSignature(secret, timestamp, raw);
  const provided = (header(headers, "X-Rkjo-Signature") ?? "").split(",").map((s) => s.trim());
  if (!provided.some((p) => timingSafeEqual(p, expected))) throw new InvalidSignatureError("Webhook signature mismatch.");
  return JSON.parse(new TextDecoder().decode(raw)) as WebhookEvent<T>;
}
