/** Shared-password sign-in for non-production consoles (RKJO_WEB_AUTH_MODE=password). */
import { createHash, createHmac, timingSafeEqual } from "node:crypto";

import { getPasswordLoginConfig } from "@/lib/server/config";
import type { Session } from "@/lib/server/session";

function digest(value: string): Buffer {
  return createHash("sha256").update(value, "utf8").digest();
}

export function passwordMatches(candidate: string): boolean {
  const { password } = getPasswordLoginConfig();
  // Compare fixed-length digests so neither length nor content leaks by timing.
  return timingSafeEqual(digest(candidate), digest(password));
}

/** HS256 token in the shape rkjo_api.jwt_auth.decode_access_token expects. */
export function mintAccessToken(now = Math.floor(Date.now() / 1000)): { token: string; expiresAt: number } {
  const config = getPasswordLoginConfig();
  const expiresAt = now + config.ttlSeconds;
  const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const header = encode({ alg: "HS256", typ: "JWT" });
  const payload = encode({ sub: config.subject, role: config.role, tenant_id: config.tenantId, iat: now, exp: expiresAt });
  const signature = createHmac("sha256", config.jwtSecret).update(`${header}.${payload}`).digest("base64url");
  return { token: `${header}.${payload}.${signature}`, expiresAt };
}

export function passwordSession(): Session {
  const { subject } = getPasswordLoginConfig();
  const { token, expiresAt } = mintAccessToken();
  return {
    accessToken: token,
    refreshToken: null,
    idToken: null,
    expiresAt,
    user: { sub: subject, name: "Staging", email: null },
  };
}

// Small in-memory brake on password guessing (per client address).
const attempts = new Map<string, { count: number; resetAt: number }>();
const WINDOW_MS = 10 * 60 * 1000;
const MAX_ATTEMPTS = 10;

export function tooManyAttempts(client: string, now = Date.now()): boolean {
  const entry = attempts.get(client);
  if (!entry || entry.resetAt <= now) return false;
  return entry.count >= MAX_ATTEMPTS;
}

export function recordFailure(client: string, now = Date.now()): void {
  const entry = attempts.get(client);
  if (!entry || entry.resetAt <= now) attempts.set(client, { count: 1, resetAt: now + WINDOW_MS });
  else entry.count += 1;
  if (attempts.size > 10_000) attempts.clear();
}
