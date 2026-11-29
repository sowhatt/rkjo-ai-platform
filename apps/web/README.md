# RKJO web console

The everyday interface of the platform: sign in with the organisation's
identity provider, chat with the assistant, import documents, run and follow
workflows, and (for admins) manage per-application API keys.

The console is a client of the public **/v1 API** only.

## How it works

```
browser ──cookie──▶ Next.js (BFF) ──Bearer <user token>──▶ RKJO API /v1
                       │
                       └── OIDC code + PKCE ──▶ identity provider (Keycloak…)
```

- `/auth/login` starts an OpenID Connect Authorization Code flow with PKCE,
  `state` and `nonce`. `/auth/callback` exchanges the code server-side.
- Tokens are stored in an **AES-256-GCM encrypted, httpOnly, SameSite=Lax**
  cookie (split across `rkjo_session.N` when large). Browser JavaScript never
  sees a token; `/api/session` only returns the user's name, role and tenant.
- `/api/v1/*` relays to `${RKJO_API_URL}/v1/*`, attaching the user's bearer.
  Only known roots are relayed (`me`, `chat`, `conversations`, `documents`,
  `workflows`, `admin`, `webhooks`); client `Authorization`, `X-API-Key`,
  tenant headers and cookies are never forwarded; mutations must carry the
  console's own `Origin` (CSRF guard).
- Access tokens close to expiry are refreshed with the refresh token.
- `/auth/logout` (POST) clears the session and ends the IdP session.
- The API stays the only authority on permissions: the console hides the admin
  menu for non-admins, but every call is enforced by `/v1`.

## Configuration

| Variable | Required | Purpose |
| --- | --- | --- |
| `RKJO_API_URL` | yes | Base URL of the RKJO API (default `http://127.0.0.1:8000`). |
| `RKJO_WEB_BASE_URL` | yes | Public URL of the console, e.g. `https://console.rkjo.example`. HTTPS turns on `Secure` cookies. |
| `RKJO_WEB_SESSION_SECRET` | yes | ≥ 32 random characters used to encrypt sessions (`openssl rand -hex 32`). Rotating it signs everyone out. |
| `RKJO_OIDC_ISSUER` | yes | Same issuer the API trusts. `RKJO_WEB_OIDC_ISSUER` overrides it for the console only. |
| `RKJO_WEB_OIDC_CLIENT_ID` | yes | OIDC client of the console. |
| `RKJO_WEB_OIDC_CLIENT_SECRET` | no | Set for a confidential client (recommended). Leave empty for a public PKCE client. |
| `RKJO_WEB_OIDC_SCOPES` | no | Default `openid profile email`. |

### Staging sign-in without an identity provider

For staging or demos only, `RKJO_WEB_AUTH_MODE=password` replaces OIDC with one
shared password. The console then mints its own 12-hour HS256 token, signed
with the API's `RKJO_JWT_SECRET`, for one fixed tenant and role. It is refused
when `APP_ENV=production`.

| Variable | Purpose |
| --- | --- |
| `RKJO_WEB_AUTH_MODE` | `password` (default `oidc`). |
| `RKJO_WEB_LOGIN_PASSWORD` | Shared password, at least 12 characters. |
| `RKJO_JWT_SECRET` | Same value as the API's. |
| `RKJO_WEB_LOGIN_TENANT` | Tenant every signed-in user works in. |
| `RKJO_WEB_LOGIN_ROLE` | `admin` (default), `operator` or `viewer`. |
| `RKJO_WEB_LOGIN_SUBJECT` | Subject of the token, default `staging-user`. |

The OIDC variables are not needed in this mode.

### Identity provider client (Keycloak example)

Create a client `rkjo-web` in the realm the API trusts:

- Client authentication **on** (confidential), standard flow **on**, direct
  access grants **off**, PKCE method `S256`.
- Valid redirect URI: `${RKJO_WEB_BASE_URL}/auth/callback`.
  Post-logout redirect URI: `${RKJO_WEB_BASE_URL}/login?logout=1`.
- The **access token** must satisfy the API (`rkjo_api.oidc_auth`): audience
  `RKJO_OIDC_AUDIENCE`, and the `role` / `organization` claims. Reuse the same
  protocol mappers as the API's existing clients (audience mapper + role +
  organization).

## Development

```bash
npm ci
npm run dev        # http://localhost:3000
npm run lint -- --max-warnings=0
npm run build
node tests/proxy-security.mjs   # legacy relay routes
node tests/console-auth.mjs     # login, session, refresh, /v1 relay, CSRF, logout
node tests/console-password.mjs # staging password sign-in
```

Both tests run the real `next start` server against synthetic upstreams.

## Pages

| Path | What |
| --- | --- |
| `/` | Today: quick question, latest runs and documents |
| `/assistant` | Multi-turn chat with cited sources (`POST /v1/chat`) |
| `/documents` | Library and drag-and-drop import (`GET/POST /v1/documents`) |
| `/workflows` | Start a run from a tenant template, follow recent runs (`/v1/workflows…`) |
| `/workflows/runs/[id]` | Step status and output, auto-refreshing while running |
| `/admin/keys` | Admin: apps and their API keys, issue (secret shown once) and revoke |

The client for these calls lives in `src/lib/rkjo-client.ts`; the `/v1`
contract is published by the API at `/v1/openapi.json`.

The older pages (`/courses`, `/omnichannel`, `/dashboard`, `/admin/omnichannel/…`)
are unchanged and keep their own bearer-header relays.
