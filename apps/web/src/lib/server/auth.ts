import type { NextRequest, NextResponse } from "next/server";

import { refreshSession } from "@/lib/server/oidc";
import { readSession, writeSession, type Session } from "@/lib/server/session";

const REFRESH_MARGIN_SECONDS = 30;

/**
 * Returns a usable session, refreshing the access token when it is about to
 * expire. `commit` must be called on the outgoing response so a refreshed
 * session is persisted.
 */
export async function currentSession(request: NextRequest): Promise<{
  session: Session | null;
  commit: (response: NextResponse) => NextResponse;
}> {
  const session = readSession(request.cookies);
  const keep = (response: NextResponse) => response;
  if (!session) return { session: null, commit: keep };
  if (session.expiresAt - REFRESH_MARGIN_SECONDS > Math.floor(Date.now() / 1000)) {
    return { session, commit: keep };
  }
  const refreshed = await refreshSession(session);
  if (!refreshed) return { session: null, commit: keep };
  return {
    session: refreshed,
    commit: (response) => {
      writeSession(response, refreshed);
      return response;
    },
  };
}
