/** Server-side web console configuration. Nothing here reaches the browser. */
export type WebAuthMode = "oidc" | "password";

export type WebAuthConfig = {
  mode: WebAuthMode;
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

/**
 * `password` is a single shared password for non-production environments
 * (staging, demos): the console mints a short-lived HS256 token the API
 * trusts through RKJO_JWT_SECRET. Production must use OIDC.
 */
export function authMode(): WebAuthMode {
  const mode = (process.env.RKJO_WEB_AUTH_MODE ?? "oidc").trim().toLowerCase() || "oidc";
  if (mode !== "oidc" && mode !== "password") throw new Error("RKJO_WEB_AUTH_MODE must be oidc or password.");
  if (mode === "password" && (process.env.APP_ENV ?? "").trim().toLowerCase() === "production") {
    throw new Error("RKJO_WEB_AUTH_MODE=password is refused when APP_ENV=production.");
  }
  return mode;
}

export type PasswordLoginConfig = {
  password: string;
  jwtSecret: string;
  tenantId: string;
  role: "viewer" | "operator" | "admin";
  subject: string;
  ttlSeconds: number;
};

export function getPasswordLoginConfig(): PasswordLoginConfig {
  const password = required("RKJO_WEB_LOGIN_PASSWORD");
  if (password.length < 12) throw new Error("RKJO_WEB_LOGIN_PASSWORD must be at least 12 characters.");
  const jwtSecret = required("RKJO_JWT_SECRET");
  const role = (process.env.RKJO_WEB_LOGIN_ROLE ?? "admin").trim().toLowerCase();
  if (role !== "viewer" && role !== "operator" && role !== "admin") {
    throw new Error("RKJO_WEB_LOGIN_ROLE must be viewer, operator or admin.");
  }
  return {
    password,
    jwtSecret,
    tenantId: required("RKJO_WEB_LOGIN_TENANT"),
    role,
    subject: process.env.RKJO_WEB_LOGIN_SUBJECT?.trim() || "staging-user",
    ttlSeconds: 60 * 60 * 12,
  };
}

export function getAuthConfig(): WebAuthConfig {
  const baseUrl = required("RKJO_WEB_BASE_URL").replace(/\/+$/, "");
  const sessionSecret = required("RKJO_WEB_SESSION_SECRET");
  if (sessionSecret.length < 32) {
    throw new Error("RKJO_WEB_SESSION_SECRET must be at least 32 characters.");
  }
  const mode = authMode();
  const oidc = mode === "oidc";
  return {
    mode,
    // The web client trusts the same issuer as the API validates.
    issuer: oidc ? (process.env.RKJO_WEB_OIDC_ISSUER ?? required("RKJO_OIDC_ISSUER")).trim().replace(/\/+$/, "") : "",
    clientId: oidc ? required("RKJO_WEB_OIDC_CLIENT_ID") : "",
    clientSecret: process.env.RKJO_WEB_OIDC_CLIENT_SECRET?.trim() || null,
    scopes: process.env.RKJO_WEB_OIDC_SCOPES?.trim() || "openid profile email",
    baseUrl,
    sessionSecret,
    secureCookies: baseUrl.startsWith("https://"),
  };
}
