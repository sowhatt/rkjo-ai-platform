import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

import { authMode, getAuthConfig } from "@/lib/server/config";
import { isSameOrigin } from "@/lib/server/csrf";
import { passwordMatches, passwordSession, recordFailure, tooManyAttempts } from "@/lib/server/password-login";
import { safeReturnTo, writeSession } from "@/lib/server/session";

export const dynamic = "force-dynamic";

/** POST /auth/password: form sign-in when RKJO_WEB_AUTH_MODE=password. */
export async function POST(request: NextRequest) {
  let baseUrl: string;
  try {
    if (authMode() !== "password") return NextResponse.json({ detail: "Not found." }, { status: 404 });
    baseUrl = getAuthConfig().baseUrl;
  } catch {
    return NextResponse.json({ detail: "Console misconfigured." }, { status: 500 });
  }
  if (!isSameOrigin(request)) return NextResponse.json({ detail: "Cross-origin request refused." }, { status: 403 });

  const form = await request.formData().catch(() => null);
  const password = form?.get("password");
  const returnTo = safeReturnTo(typeof form?.get("returnTo") === "string" ? (form?.get("returnTo") as string) : null);
  const client = (request.headers.get("x-forwarded-for") ?? "").split(",")[0].trim() || "unknown";
  const fail = (reason: string) => {
    const query = new URLSearchParams({ error: reason });
    if (returnTo !== "/") query.set("returnTo", returnTo);
    return NextResponse.redirect(`${baseUrl}/login?${query}`, 303);
  };

  if (tooManyAttempts(client)) return fail("throttled");
  try {
    if (typeof password !== "string" || !passwordMatches(password)) {
      recordFailure(client);
      return fail("password");
    }
    const response = NextResponse.redirect(`${baseUrl}${returnTo}`, 303);
    writeSession(response, passwordSession());
    response.headers.set("Cache-Control", "no-store");
    return response;
  } catch {
    return fail("unavailable");
  }
}
