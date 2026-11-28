import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/**
 * Sends anonymous visitors of console pages to /login. This only checks that a
 * session cookie exists; the BFF decrypts it and the API verifies the token.
 */
export function proxy(request: NextRequest) {
  if (request.cookies.has("rkjo_session.0")) return NextResponse.next();
  const url = request.nextUrl.clone();
  url.pathname = "/login";
  url.search = "";
  const returnTo = request.nextUrl.pathname + request.nextUrl.search;
  if (returnTo !== "/") url.searchParams.set("returnTo", returnTo);
  return NextResponse.redirect(url);
}

export const config = {
  matcher: ["/", "/assistant/:path*", "/documents/:path*", "/workflows/:path*", "/admin/keys/:path*"],
};
