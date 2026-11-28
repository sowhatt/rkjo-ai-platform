/**
 * Encrypted, httpOnly cookie session for the web console (BFF pattern).
 * Tokens never reach browser JavaScript: the browser only holds an opaque
 * AES-256-GCM blob, and route handlers attach the bearer server-side.
 */
import { createCipheriv, createDecipheriv, hkdfSync, randomBytes } from "node:crypto";
import type { NextResponse } from "next/server";

import { getAuthConfig } from "@/lib/server/config";

export const SESSION_COOKIE = "rkjo_session";
export const LOGIN_COOKIE = "rkjo_login";
const CHUNK_SIZE = 3800;
const MAX_CHUNKS = 6;
const SESSION_MAX_AGE_SECONDS = 60 * 60 * 12;
const LOGIN_MAX_AGE_SECONDS = 60 * 10;

export type Session = {
  accessToken: string;
  refreshToken: string | null;
  idToken: string | null;
  expiresAt: number; // epoch seconds of the access token
  user: { sub: string; name: string | null; email: string | null };
};

export type LoginState = {
  state: string;
  nonce: string;
  verifier: string;
  returnTo: string;
};

type CookieReader = { get(name: string): { value: string } | undefined };

function key(purpose: string): Buffer {
  const { sessionSecret } = getAuthConfig();
  return Buffer.from(hkdfSync("sha256", sessionSecret, "rkjo-web", purpose, 32));
}

export function seal(value: unknown, purpose: string): string {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key(purpose), iv);
  const body = Buffer.concat([cipher.update(JSON.stringify(value), "utf8"), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), body]).toString("base64url");
}

export function unseal<T>(sealed: string | undefined, purpose: string): T | null {
  if (!sealed) return null;
  try {
    const raw = Buffer.from(sealed, "base64url");
    if (raw.length < 29) return null;
    const decipher = createDecipheriv("aes-256-gcm", key(purpose), raw.subarray(0, 12));
    decipher.setAuthTag(raw.subarray(12, 28));
    const plain = Buffer.concat([decipher.update(raw.subarray(28)), decipher.final()]);
    return JSON.parse(plain.toString("utf8")) as T;
  } catch {
    return null;
  }
}

function cookieOptions(maxAge: number) {
  return {
    httpOnly: true,
    secure: getAuthConfig().secureCookies,
    sameSite: "lax" as const,
    path: "/",
    maxAge,
  };
}

export function readSession(cookies: CookieReader): Session | null {
  const count = Number(cookies.get(SESSION_COOKIE)?.value ?? "0");
  if (!Number.isInteger(count) || count < 1 || count > MAX_CHUNKS) return null;
  let sealed = "";
  for (let i = 0; i < count; i += 1) {
    const part = cookies.get(`${SESSION_COOKIE}.${i}`)?.value;
    if (!part) return null;
    sealed += part;
  }
  return unseal<Session>(sealed, "session");
}

export function writeSession(response: NextResponse, session: Session): void {
  const sealed = seal(session, "session");
  const chunks = Math.ceil(sealed.length / CHUNK_SIZE);
  if (chunks > MAX_CHUNKS) throw new Error("Session too large for cookies.");
  const options = cookieOptions(SESSION_MAX_AGE_SECONDS);
  response.cookies.set(SESSION_COOKIE, String(chunks), options);
  for (let i = 0; i < MAX_CHUNKS; i += 1) {
    if (i < chunks) {
      response.cookies.set(`${SESSION_COOKIE}.${i}`, sealed.slice(i * CHUNK_SIZE, (i + 1) * CHUNK_SIZE), options);
    } else {
      response.cookies.set(`${SESSION_COOKIE}.${i}`, "", { ...options, maxAge: 0 });
    }
  }
}

export function clearSession(response: NextResponse): void {
  const options = cookieOptions(0);
  response.cookies.set(SESSION_COOKIE, "", options);
  for (let i = 0; i < MAX_CHUNKS; i += 1) response.cookies.set(`${SESSION_COOKIE}.${i}`, "", options);
}

export function readLoginState(cookies: CookieReader): LoginState | null {
  return unseal<LoginState>(cookies.get(LOGIN_COOKIE)?.value, "login");
}

export function writeLoginState(response: NextResponse, state: LoginState): void {
  response.cookies.set(LOGIN_COOKIE, seal(state, "login"), cookieOptions(LOGIN_MAX_AGE_SECONDS));
}

export function clearLoginState(response: NextResponse): void {
  response.cookies.set(LOGIN_COOKIE, "", cookieOptions(0));
}

/** Only same-site relative paths are accepted as post-login destinations. */
export function safeReturnTo(value: string | null | undefined): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || /[\\\x00-\x1f]/.test(value)) {
    return "/";
  }
  if (value.startsWith("/auth/")) return "/";
  return value;
}
