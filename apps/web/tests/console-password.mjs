/**
 * Staging sign-in (RKJO_WEB_AUTH_MODE=password) against the real `next start`
 * server: wrong password, throttling-free success, HS256 token accepted by a
 * synthetic API that verifies it like rkjo_api.jwt_auth, CSRF and logout.
 * Run after `npm run build`: node tests/console-password.mjs
 */
import assert from 'node:assert/strict';
import { createHmac, randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { spawn } from 'node:child_process';
import { once } from 'node:events';

const listen = async (server) => { server.listen(0, '127.0.0.1'); await once(server, 'listening'); return server.address().port; };
const jwtSecret = randomBytes(32).toString('hex');
const password = 'staging-password-123';

function verify(token) {
  const [h, p, s] = (token ?? '').split('.');
  if (!s) return null;
  const expected = createHmac('sha256', jwtSecret).update(`${h}.${p}`).digest('base64url');
  if (expected !== s) return null;
  const header = JSON.parse(Buffer.from(h, 'base64url'));
  if (header.alg !== 'HS256') return null;
  return JSON.parse(Buffer.from(p, 'base64url'));
}

const seen = [];
const api = createServer((req, res) => {
  const claims = verify((req.headers.authorization ?? '').replace(/^Bearer /, ''));
  seen.push({ url: req.url, claims });
  if (!claims) { res.writeHead(401, { 'Content-Type': 'application/json' }); return res.end('{"detail":"bad token"}'); }
  res.writeHead(200, { 'Content-Type': 'application/json' });
  if (req.url === '/v1/me') return res.end(JSON.stringify({ subject: claims.sub, tenant_id: claims.tenant_id, role: claims.role, app_id: null }));
  res.end('{"items":[]}');
});
const apiPort = await listen(api);

const reserved = createServer(); const port = await listen(reserved); await new Promise((r) => reserved.close(r));
const base = `http://127.0.0.1:${port}`;
const next = spawn(process.execPath, ['node_modules/next/dist/bin/next', 'start', '--hostname', '127.0.0.1', '--port', String(port)], {
  env: {
    ...process.env,
    APP_ENV: 'staging',
    RKJO_API_URL: `http://127.0.0.1:${apiPort}`,
    RKJO_WEB_AUTH_MODE: 'password',
    RKJO_WEB_LOGIN_PASSWORD: password,
    RKJO_WEB_LOGIN_TENANT: 'tenant-staging',
    RKJO_JWT_SECRET: jwtSecret,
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
const form = (fields) => ({
  method: 'POST',
  headers: { Origin: base, 'Content-Type': 'application/x-www-form-urlencoded' },
  body: new URLSearchParams(fields).toString(),
});

try {
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error('Next startup timeout')), 20000);
    next.stdout.on('data', (d) => { if (d.toString().includes('Ready')) { clearTimeout(timer); resolve(); } });
    next.on('exit', (c) => { clearTimeout(timer); reject(Error(`Next exited: ${c}`)); });
  });
  const jar = new Jar();

  // The login page shows the password form; /auth/login never goes to an IdP.
  const page = await (await go(jar, '/login')).text();
  assert.ok(page.includes('action="/auth/password"'));
  const start = await go(jar, '/auth/login?returnTo=/documents');
  assert.equal(start.status, 302);
  assert.equal(start.headers.get('location'), `${base}/login?returnTo=%2Fdocuments`);

  // Wrong password and cross-origin posts are refused without a session.
  const wrong = await go(jar, '/auth/password', form({ password: 'nope', returnTo: '/documents' }));
  assert.equal(wrong.status, 303);
  assert.match(wrong.headers.get('location'), /\/login\?error=password&returnTo=%2Fdocuments$/);
  assert.ok(!jar.cookies.has('rkjo_session.0'));
  const foreign = await go(jar, '/auth/password', { ...form({ password }), headers: { ...form({}).headers, Origin: 'https://evil.example' } });
  assert.equal(foreign.status, 403);
  assert.ok(!jar.cookies.has('rkjo_session.0'));

  // Right password: session cookie, redirect to returnTo, token trusted by the API.
  const ok = await go(jar, '/auth/password', form({ password, returnTo: '/documents' }));
  assert.equal(ok.status, 303);
  assert.equal(ok.headers.get('location'), `${base}/documents`);
  assert.ok(jar.cookies.has('rkjo_session.0'));
  const session = await (await go(jar, '/api/session')).json();
  assert.equal(session.authenticated, true);
  assert.equal(session.role, 'admin');
  assert.equal(session.tenant_id, 'tenant-staging');
  const docs = await go(jar, '/api/v1/documents');
  assert.equal(docs.status, 200);
  const claims = seen.at(-1).claims;
  assert.equal(claims.tenant_id, 'tenant-staging');
  assert.ok(claims.exp > claims.iat && claims.sub);

  // Logout returns to the login page.
  const out = await go(jar, '/auth/logout', { method: 'POST', headers: { Origin: base } });
  assert.equal(out.status, 303);
  assert.equal(out.headers.get('location'), `${base}/login?logout=1`);
  assert.ok(!jar.cookies.has('rkjo_session.0'));

  console.log('PASS: staging password sign-in, HS256 token for the API, CSRF, logout.');
} finally {
  next.kill(); if (next.exitCode === null) await once(next, 'exit');
  await new Promise((r) => api.close(r));
}
