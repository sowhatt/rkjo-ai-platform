import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

import { currentSession } from "@/lib/server/auth";
import { apiBaseUrl } from "@/lib/server/config";
import { decodeJwtPayload } from "@/lib/server/oidc";

export const dynamic = "force-dynamic";

/** Who is signed in, for the console chrome. Never returns tokens. */
export async function GET(request: NextRequest) {
  const { session, commit } = await currentSession(request);
  const headers = { "Cache-Control": "no-store" };
  if (!session) return NextResponse.json({ authenticated: false }, { status: 401, headers });

  let role: string | null = null;
  let tenantId: string | null = null;
  try {
    const me = await fetch(`${apiBaseUrl()}/v1/me`, {
      headers: { Authorization: `Bearer ${session.accessToken}`, Accept: "application/json" },
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(5000),
    });
    if (me.ok && (me.headers.get("content-type") ?? "").includes("application/json")) {
      const body = (await me.json()) as { role?: unknown; tenant_id?: unknown };
      role = typeof body.role === "string" ? body.role : null;
      tenantId = typeof body.tenant_id === "string" ? body.tenant_id : null;
    }
  } catch {}
  if (!role) {
    // Display hint only; the API enforces every permission itself.
    const claims = decodeJwtPayload(session.accessToken);
    role = typeof claims?.role === "string" ? claims.role : null;
    tenantId = tenantId ?? (typeof claims?.organization === "string" ? claims.organization : null);
  }
  return commit(
    NextResponse.json(
      { authenticated: true, user: session.user, role, tenant_id: tenantId, expires_at: session.expiresAt },
      { headers },
    ),
  );
}
