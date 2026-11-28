/** Server-side web console configuration. Nothing here reaches the browser. */
export type WebAuthConfig = {
  issuer: string;
  clientId: string;
  clientSecret: string | null;
  scopes: string;
  baseUrl: string;
  sessionSecret: string;
  secureCookies: boolean;
};

function required(name: string): string {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`${name} is not configured.`);
  return value;
}

export function apiBaseUrl(): string {
  return (process.env.RKJO_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
}

export function getAuthConfig(): WebAuthConfig {
  const baseUrl = required("RKJO_WEB_BASE_URL").replace(/\/+$/, "");
  const sessionSecret = required("RKJO_WEB_SESSION_SECRET");
  if (sessionSecret.length < 32) {
    throw new Error("RKJO_WEB_SESSION_SECRET must be at least 32 characters.");
  }
  return {
    // The web client trusts the same issuer as the API validates.
    issuer: (process.env.RKJO_WEB_OIDC_ISSUER ?? required("RKJO_OIDC_ISSUER")).trim().replace(/\/+$/, ""),
    clientId: required("RKJO_WEB_OIDC_CLIENT_ID"),
    clientSecret: process.env.RKJO_WEB_OIDC_CLIENT_SECRET?.trim() || null,
    scopes: process.env.RKJO_WEB_OIDC_SCOPES?.trim() || "openid profile email",
    baseUrl,
    sessionSecret,
    secureCookies: baseUrl.startsWith("https://"),
  };
}
