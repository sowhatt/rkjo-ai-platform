import { getAuthConfig } from "@/lib/server/config";

/**
 * Cookie-authenticated mutations must come from the console itself.
 * Browsers always send Origin on cross-origin and on same-origin POST/PUT/
 * DELETE fetches, so a missing or foreign Origin is refused.
 */
export function isSameOrigin(request: Request): boolean {
  const origin = request.headers.get("origin");
  if (!origin) return false;
  try {
    return origin === new URL(getAuthConfig().baseUrl).origin;
  } catch {
    return false;
  }
}
