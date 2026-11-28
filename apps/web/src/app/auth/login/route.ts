import { NextResponse } from "next/server";

import { authorizationUrl, randomToken } from "@/lib/server/oidc";
import { getAuthConfig } from "@/lib/server/config";
import { safeReturnTo, writeLoginState } from "@/lib/server/session";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const returnTo = safeReturnTo(new URL(request.url).searchParams.get("returnTo"));
  try {
    const state = randomToken();
    const nonce = randomToken();
    const verifier = randomToken(48);
    const response = NextResponse.redirect(await authorizationUrl(state, nonce, verifier), 302);
    writeLoginState(response, { state, nonce, verifier, returnTo });
    response.headers.set("Cache-Control", "no-store");
    return response;
  } catch {
    let base = new URL(request.url).origin;
    try {
      base = getAuthConfig().baseUrl;
    } catch {}
    return NextResponse.redirect(`${base}/login?error=unavailable`, 302);
  }
}
