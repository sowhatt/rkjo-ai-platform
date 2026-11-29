/**
 * OIDC Authorization Code + PKCE client for the web console.
 * The API remains the only authority that verifies access-token signatures
 * (rkjo_api.oidc_auth). Here we validate the id_token claims we rely on for
 * display and replay protection (iss, aud, nonce, exp); the token itself is
 * obtained over a direct TLS back-channel from the discovered token endpoint.
 */
import { createHash, randomBytes } from "node:crypto";

import { getAuthConfig } from "@/lib/server/config";
import type { Session } from "@/lib/server/session";

type Discovery = {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  end_session_endpoint?: string;
};

type TokenResponse = {
  access_token?: string;
  refresh_token?: string;
  id_token?: string;
  expires_in?: number;
  token_type?: string;
};

let cached: { issuer: string; value: Discovery; at: number } | null = null;
const DISCOVERY_TTL_MS = 5 * 60 * 1000;

export class OidcError extends Error {}

function sameOriginAsIssuer(url: string, issuer: string): boolean {
  try {
    return new URL(url).origin === new URL(issuer).origin;
  } catch {
    return false;
  }
}

export async function discover(): Promise<Discovery> {
  const { issuer } = getAuthConfig();
  if (cached && cached.issuer === issuer && Date.now() - cached.at < DISCOVERY_TTL_MS) return cached.value;
  const response = await fetch(`${issuer}/.well-known/openid-configuration`, {
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) throw new OidcError(`OIDC discovery failed (${response.status}).`);
  const value = (await response.json()) as Discovery;
  if (value.issuer?.replace(/\/+$/, "") !== issuer) throw new OidcError("OIDC discovery issuer mismatch.");
  for (const endpoint of [value.authorization_endpoint, value.token_endpoint]) {
    if (typeof endpoint !== "string" || !sameOriginAsIssuer(endpoint, issuer)) {
      throw new OidcError("OIDC endpoints must be served by the configured issuer.");
    }
  }
  if (value.end_session_endpoint && !sameOriginAsIssuer(value.end_session_endpoint, issuer)) {
    delete value.end_session_endpoint;
  }
  cached = { issuer, value, at: Date.now() };
  return value;
}

export function randomToken(bytes = 32): string {
  return randomBytes(bytes).toString("base64url");
}

export function pkceChallenge(verifier: string): string {
  return createHash("sha256").update(verifier).digest("base64url");
}

export function redirectUri(): string {
  return `${getAuthConfig().baseUrl}/auth/callback`;
}

export async function authorizationUrl(state: string, nonce: string, verifier: string): Promise<string> {
  const config = getAuthConfig();
  const { authorization_endpoint } = await discover();
  const url = new URL(authorization_endpoint);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("client_id", config.clientId);
  url.searchParams.set("redirect_uri", redirectUri());
  url.searchParams.set("scope", config.scopes);
  url.searchParams.set("state", state);
  url.searchParams.set("nonce", nonce);
  url.searchParams.set("code_challenge", pkceChallenge(verifier));
  url.searchParams.set("code_challenge_method", "S256");
  return url.toString();
}

async function tokenRequest(params: Record<string, string>): Promise<TokenResponse> {
  const config = getAuthConfig();
  const { token_endpoint } = await discover();
  const body = new URLSearchParams({ client_id: config.clientId, ...params });
  if (config.clientSecret) body.set("client_secret", config.clientSecret);
  const response = await fetch(token_endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
    body,
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(8000),
  });
  if (!response.ok) throw new OidcError(`OIDC token endpoint rejected the request (${response.status}).`);
  return (await response.json()) as TokenResponse;
}

export function decodeJwtPayload(token: string): Record<string, unknown> | null {
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  try {
    const payload = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
    return payload && typeof payload === "object" ? payload : null;
  } catch {
    return null;
  }
}

function sessionFromTokens(tokens: TokenResponse, previous: Session | null, nonce: string | null): Session {
  const config = getAuthConfig();
  if (!tokens.access_token || (tokens.token_type && tokens.token_type.toLowerCase() !== "bearer")) {
    throw new OidcError("OIDC provider returned no bearer access token.");
  }
  const idToken = tokens.id_token ?? previous?.idToken ?? null;
  let user = previous?.user ?? null;
  if (tokens.id_token) {
    const claims = decodeJwtPayload(tokens.id_token);
    const aud = claims?.aud;
    const audiences = Array.isArray(aud) ? aud : [aud];
    const now = Math.floor(Date.now() / 1000);
    if (
      !claims ||
      String(claims.iss ?? "").replace(/\/+$/, "") !== config.issuer ||
      !audiences.includes(config.clientId) ||
      typeof claims.exp !== "number" ||
      claims.exp < now - 60 ||
      typeof claims.sub !== "string" ||
      (nonce !== null && claims.nonce !== nonce) ||
      (previous && previous.user.sub !== claims.sub)
    ) {
      throw new OidcError("OIDC id_token failed validation.");
    }
    user = {
      sub: claims.sub,
      name: typeof claims.name === "string" ? claims.name : typeof claims.preferred_username === "string" ? claims.preferred_username : null,
      email: typeof claims.email === "string" ? claims.email : null,
    };
  }
  if (!user) throw new OidcError("OIDC provider returned no id_token.");
  const expiresIn = typeof tokens.expires_in === "number" && tokens.expires_in > 0 ? tokens.expires_in : 300;
  return {
    accessToken: tokens.access_token,
    refreshToken: tokens.refresh_token ?? previous?.refreshToken ?? null,
    idToken,
    expiresAt: Math.floor(Date.now() / 1000) + expiresIn,
    user,
  };
}

export async function exchangeCode(code: string, verifier: string, nonce: string): Promise<Session> {
  const tokens = await tokenRequest({
    grant_type: "authorization_code",
    code,
    redirect_uri: redirectUri(),
    code_verifier: verifier,
  });
  return sessionFromTokens(tokens, null, nonce);
}

export async function refreshSession(session: Session): Promise<Session | null> {
  if (!session.refreshToken) return null;
  try {
    const tokens = await tokenRequest({ grant_type: "refresh_token", refresh_token: session.refreshToken });
    return sessionFromTokens(tokens, session, null);
  } catch {
    return null;
  }
}

export async function endSessionUrl(idToken: string | null): Promise<string | null> {
  try {
    if (getAuthConfig().mode !== "oidc") return null;
    const { end_session_endpoint } = await discover();
    if (!end_session_endpoint) return null;
    const url = new URL(end_session_endpoint);
    url.searchParams.set("client_id", getAuthConfig().clientId);
    url.searchParams.set("post_logout_redirect_uri", `${getAuthConfig().baseUrl}/login?logout=1`);
    if (idToken) url.searchParams.set("id_token_hint", idToken);
    return url.toString();
  } catch {
    return null;
  }
}
