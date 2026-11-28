import { timingSafeEqual } from "node:crypto";
import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

import { getAuthConfig } from "@/lib/server/config";
import { exchangeCode } from "@/lib/server/oidc";
import { clearLoginState, readLoginState, writeSession } from "@/lib/server/session";

export const dynamic = "force-dynamic";

function sameSecret(a: string, b: string): boolean {
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  return left.length === right.length && timingSafeEqual(left, right);
}

export async function GET(request: NextRequest) {
  const { baseUrl } = getAuthConfig();
  const params = request.nextUrl.searchParams;
  const login = readLoginState(request.cookies);
  const fail = (reason: string) => {
    const response = NextResponse.redirect(`${baseUrl}/login?error=${reason}`, 302);
    clearLoginState(response);
    return response;
  };
  if (params.get("error")) return fail("denied");
  const code = params.get("code");
  const state = params.get("state");
  if (!login || !code || !state || !sameSecret(state, login.state)) return fail("state");
  try {
    const session = await exchangeCode(code, login.verifier, login.nonce);
    const response = NextResponse.redirect(`${baseUrl}${login.returnTo}`, 302);
    clearLoginState(response);
    writeSession(response, session);
    response.headers.set("Cache-Control", "no-store");
    return response;
  } catch {
    return fail("exchange");
  }
}
