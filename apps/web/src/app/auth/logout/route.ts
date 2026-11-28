import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

import { getAuthConfig } from "@/lib/server/config";
import { endSessionUrl } from "@/lib/server/oidc";
import { isSameOrigin } from "@/lib/server/csrf";
import { clearSession, readSession } from "@/lib/server/session";

export const dynamic = "force-dynamic";

/** POST only, same-origin only: a cross-site page cannot log the user out. */
export async function POST(request: NextRequest) {
  if (!isSameOrigin(request)) return NextResponse.json({ detail: "Cross-origin request refused." }, { status: 403 });
  const session = readSession(request.cookies);
  const target = (await endSessionUrl(session?.idToken ?? null)) ?? `${getAuthConfig().baseUrl}/login?logout=1`;
  const response = NextResponse.redirect(target, 303);
  clearSession(response);
  return response;
}
