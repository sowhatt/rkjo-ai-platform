/**
 * End-to-end check of the console login (OIDC code + PKCE), encrypted session,
 * token refresh, /v1 BFF relay, CSRF guard and logout, against the real
 * `next start` server. The identity provider and API are synthetic.
 * Run after `npm run build`: node tests/console-auth.mjs
 */
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { spawn } from 'node:child_process';
import { once } from 'node:events';

const b64url = (v) => Buffer.from(v).toString('base64url');
const jwt = (claims) => `${b64url(JSON.stringify({ alg: 'none', kid: 'k' }))}.${b64url(JSON.stringify(claims))}.sig`;
const listen = async (server) => { server.listen(0, '127.0.0.1'); await once(server, 'listening'); return server.address().port; };
const readBody = async (req) => { let b = ''; for await (const c of req) b += c; return b; };

// ---- Synthetic identity provider -------------------------------------------
const idp = { codes: new Map(), tokenCalls: [], expiresIn: 3600, issued: 0 };
const idpServer = createServer(async (req, res) => {
  const url = new URL(req.url, issuer);
  if (url.pathname === '/realms/rkjo/.well-known/openid-configuration') {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    return res.end(JSON.stringify({
      issuer,
      authorization_endpoint: `${issuer}/auth`,
      token_endpoint: `${issuer}/token`,
      end_session_endpoint: `${issuer}/logout`,
    }));
  }
  if (url.pathname === '/realms/rkjo/token') {
    const form = new URLSearchParams(await readBody(req));
    idp.tokenCalls.push(Object.fromEntries(form));
    if (form.get('client_id') !== 'rkjo-web' || form.get('client_secret') !== 'web-secret') {
      res.writeHead(401, { 'Content-Type': 'application/json' }); return res.end('{"error":"invalid_client"}');
    }
    let nonce = null;
    if (form.get('grant_type') === 'authorization_code') {
      const entry = idp.codes.get(form.get('code'));
      idp.codes.delete(form.get('code'));
      const challenge = createHash('sha256').update(form.get('code_verifier') ?? '').digest('base64url');
      if (!entry || entry.challenge !== challenge || form.get('redirect_uri') !== `${base}/auth/callback`) {
        res.writeHead(400, { 'Content-Type': 'application/json' }); return res.end('{"error":"invalid_grant"}');
      }
      nonce = entry.nonce;
    } else if (form.get('grant_type') !== 'refresh_token' || !form.get('refresh_token')?.startsWith('refresh-')) {
      res.writeHead(400, { 'Content-Type': 'application/json' }); return res.end('{"error":"invalid_grant"}');
    }
    idp.issued += 1;
    const now = Math.floor(Date.now() / 1000);
    res.writeHead(200, { 'Content-Type': 'application/json' });
    return res.end(JSON.stringify({
      token_type: 'Bearer',
      // Large token: exercises chunked session cookies.
      access_token: `access-${idp.issued}-${'x'.repeat(5000)}`,
      refresh_token: `refresh-${idp.issued}`,
      expires_in: idp.expiresIn,
      id_token: jwt({ iss: issuer, aud: 'rkjo-web', sub: 'user-1', name: 'Jo Test', email: 'jo@example.test', exp: now + 300, iat: now, ...(nonce ? { nonce } : {}) }),
    }));
  }
  res.writeHead(404); res.end();
});
const idpPort = await listen(idpServer);
const issuer = `http://127.0.0.1:${idpPort}/realms/rkjo`;

// ---- Synthetic /v1 API ------------------------------------------------------
const calls = [];
const api = createServer(async (req, res) => {
  calls.push({ method: req.method, url: req.url, headers: req.headers, body: await readBody(req) });
  if (req.url === '/v1/me') {
    res.writeHead(200, { 'Content-Type': 'application/json', 'Set-Cookie': 'leak=1' });
    return res.end('{"subject":"user-1","tenant_id":"tenant-a","role":"admin","app_id":null}');
  }
  if (req.url.startsWith('/v1/admin/apps/a1/keys/')) { res.writeHead(204); return res.end(); }
  res.writeHead(200, { 'Content-Type': 'application/json' });
  res.end('{"ok":true}');
});
const apiPort = await listen(api);

// ---- Next server ------------------------------------------------------------
const reserved = createServer(); const port = await listen(reserved); await new Promise((r) => reserved.close(r));
const base = `http://127.0.0.1:${port}`;
const next = spawn(process.execPath, ['node_modules/next/dist/bin/next', 'start', '--hostname', '127.0.0.1', '--port', String(port)], {
  env: {
    ...process.env,
    RKJO_API_URL: `http://127.0.0.1:${apiPort}`,
    RKJO_OIDC_ISSUER: issuer,
    RKJO_WEB_OIDC_CLIENT_ID: 'rkjo-web',
    RKJO_WEB_OIDC_CLIENT_SECRET: 'web-secret',
    RKJO_WEB_BASE_URL: base,
    RKJO_WEB_SESSION_SECRET: randomBytes(32).toString('hex'),
  },
  stdio: ['ignore', 'pipe', 'pipe'],
});

class Jar {
  constructor() { this.cookies = new Map(); }
  take(response) {
    for (const line of response.headers.getSetCookie()) {
      const [pair, ...attrs] = line.split(';');
      const i = pair.indexOf('='); const name = pair.slice(0, i).trim(); const value = pair.slice(i + 1);
      const expired = attrs.some((a) => /max-age=0/i.test(a.trim())) || value === '';
      if (expired) this.cookies.delete(name); else this.cookies.set(name, value);
    }
    return response;
  }
  header() { return [...this.cookies].map(([k, v]) => `${k}=${v}`).join('; '); }
}
const go = (jar, path, init = {}) => fetch(`${base}${path}`, {
  redirect: 'manual', ...init, headers: { ...(init.headers ?? {}), Cookie: jar.header() },
}).then((r) => jar.take(r));

async function login(jar, returnTo = '/workflows') {
  const start = await go(jar, `/auth/login?returnTo=${encodeURIComponent(returnTo)}`);
  assert.equal(start.status, 302);
  const authorize = new URL(start.headers.get('location'));
  assert.equal(authorize.origin + authorize.pathname, `${issuer}/auth`);
  assert.equal(authorize.searchParams.get('code_challenge_method'), 'S256');
  assert.equal(authorize.searchParams.get('redirect_uri'), `${base}/auth/callback`);
  assert.ok(jar.cookies.has('rkjo_login'));
  const code = randomBytes(8).toString('hex');
  idp.codes.set(code, { challenge: authorize.searchParams.get('code_challenge'), nonce: authorize.searchParams.get('nonce') });
  return go(jar, `/auth/callback?code=${code}&state=${authorize.searchParams.get('state')}`);
}

try {
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error('Next startup timeout')), 20000);
    next.stdout.on('data', (d) => { if (d.toString().includes('Ready')) { clearTimeout(timer); resolve(); } });
    next.on('exit', (c) => { clearTimeout(timer); reject(Error(`Next exited: ${c}`)); });
  });

  // Anonymous visitors are sent to the login page with their destination.
  const anon = new Jar();
  const gate = await go(anon, '/documents?x=1');
  assert.ok([307, 308].includes(gate.status));
  assert.equal(new URL(gate.headers.get('location'), base).pathname, '/login');
  assert.equal(new URL(gate.headers.get('location'), base).searchParams.get('returnTo'), '/documents?x=1');
  assert.equal((await go(anon, '/api/v1/me')).status, 401);
  assert.equal((await go(anon, '/api/session')).status, 401);
  assert.equal(calls.length, 0, 'anonymous requests must not reach the API');

  // Open redirects are refused.
  const evil = new Jar();
  const evilStart = await go(evil, '/auth/login?returnTo=//evil.example/x');
  assert.equal(evilStart.status, 302);

  // Forged state is refused and leaves no session.
  const forged = new Jar();
  await go(forged, '/auth/login');
  const bad = await go(forged, '/auth/callback?code=nope&state=forged');
  assert.equal(new URL(bad.headers.get('location'), base).search, '?error=state');
  assert.ok(!forged.cookies.has('rkjo_session'));

  // Full login.
  const jar = new Jar();
  const callback = await login(jar);
  assert.equal(callback.status, 302);
  assert.equal(callback.headers.get('location'), `${base}/workflows`);
  assert.ok(!jar.cookies.has('rkjo_login'), 'login state is single use');
  assert.ok(Number(jar.cookies.get('rkjo_session')) >= 2, 'large sessions are chunked');
  const raw = [...jar.cookies.values()].join('');
  assert.ok(!raw.includes('access-') && !raw.includes('refresh-'), 'tokens are never stored in clear');
  for (const line of callback.headers.getSetCookie().filter((l) => l.startsWith('rkjo_session'))) {
    assert.match(line, /HttpOnly/i); assert.match(line, /SameSite=lax/i);
  }
  assert.equal((await go(jar, '/workflows')).status, 200);

  // Session endpoint exposes identity, never tokens.
  const who = await go(jar, '/api/session');
  const whoBody = await who.text();
  assert.equal(who.status, 200);
  assert.deepEqual(JSON.parse(whoBody).user, { sub: 'user-1', name: 'Jo Test', email: 'jo@example.test' });
  assert.equal(JSON.parse(whoBody).role, 'admin');
  assert.ok(!whoBody.includes('access-'));

  // BFF relay: bearer from session, nothing client-controlled forwarded.
  const me = await go(jar, '/api/v1/me', { headers: { Authorization: 'Bearer forged', 'X-API-Key': 'k', 'X-Tenant-ID': 'other' } });
  assert.equal(me.status, 200);
  assert.equal(me.headers.get('set-cookie'), null, 'upstream cookies are dropped');
  let call = calls.at(-1);
  assert.equal(call.url, '/v1/me');
  assert.match(call.headers.authorization, /^Bearer access-1-/);
  for (const h of ['cookie', 'x-api-key', 'x-tenant-id']) assert.equal(call.headers[h], undefined, h);

  // Query strings are preserved; unknown roots and traversal are refused.
  await go(jar, '/api/v1/workflows/runs?limit=5&cursor=abc');
  assert.equal(calls.at(-1).url, '/v1/workflows/runs?limit=5&cursor=abc');
  const before = calls.length;
  for (const path of ['/api/v1/internal/x', '/api/v1/%2e%2e/health', '/api/v1/admin/..%2Fmetrics']) {
    assert.equal((await go(jar, path)).status, 404, path);
  }
  assert.equal(calls.length, before);

  // CSRF: mutations need the console's own Origin.
  const body = JSON.stringify({ messages: [{ role: 'user', content: 'Bonjour' }] });
  const json = { 'Content-Type': 'application/json' };
  assert.equal((await go(jar, '/api/v1/chat', { method: 'POST', headers: json, body })).status, 403);
  assert.equal((await go(jar, '/api/v1/chat', { method: 'POST', headers: { ...json, Origin: 'https://evil.example' }, body })).status, 403);
  assert.equal(calls.length, before);
  const chat = await go(jar, '/api/v1/chat', { method: 'POST', headers: { ...json, Origin: base }, body });
  assert.equal(chat.status, 200);
  call = calls.at(-1);
  assert.equal(call.method, 'POST'); assert.equal(call.body, body);
  const revoke = await go(jar, '/api/v1/admin/apps/a1/keys/k1', { method: 'DELETE', headers: { Origin: base } });
  assert.equal(revoke.status, 204);

  // Tampered cookies are rejected.
  const tampered = new Jar();
  for (const [k, v] of jar.cookies) tampered.cookies.set(k, k === 'rkjo_session.0' ? `A${v.slice(1)}` : v);
  assert.equal((await go(tampered, '/api/v1/me')).status, 401);

  // Refresh: an access token about to expire is renewed transparently.
  const short = new Jar();
  idp.expiresIn = 5;
  await login(short);
  idp.expiresIn = 3600;
  const refreshed = await go(short, '/api/v1/me');
  assert.equal(refreshed.status, 200);
  assert.equal(idp.tokenCalls.at(-1).grant_type, 'refresh_token');
  assert.match(calls.at(-1).headers.authorization, new RegExp(`^Bearer access-${idp.issued}-`));
  assert.ok(refreshed.headers.getSetCookie().some((l) => l.startsWith('rkjo_session.0=')), 'refreshed session persisted');
  const callsAfterRefresh = idp.tokenCalls.length;
  await go(short, '/api/v1/me');
  assert.equal(idp.tokenCalls.length, callsAfterRefresh, 'refreshed token is reused');

  // Logout: POST + same origin, clears the session and ends the IdP session.
  assert.equal((await go(jar, '/auth/logout', { method: 'POST', headers: { Origin: 'https://evil.example' } })).status, 403);
  const out = await go(jar, '/auth/logout', { method: 'POST', headers: { Origin: base } });
  assert.equal(out.status, 303);
  const end = new URL(out.headers.get('location'));
  assert.equal(end.origin + end.pathname, `${issuer}/logout`);
  assert.equal(end.searchParams.get('post_logout_redirect_uri'), `${base}/login?logout=1`);
  assert.ok(!jar.cookies.has('rkjo_session.0'));
  assert.equal((await go(jar, '/api/v1/me')).status, 401);

  console.log('PASS: console OIDC login (PKCE, state, nonce), encrypted chunked session, refresh, /v1 relay isolation, CSRF, logout.');
} finally {
  next.kill(); if (next.exitCode === null) await once(next, 'exit');
  await new Promise((r) => api.close(r));
  await new Promise((r) => idpServer.close(r));
}
