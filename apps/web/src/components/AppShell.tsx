"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { rkjo, type SessionInfo } from "@/lib/rkjo-client";

const SessionContext = createContext<SessionInfo | null>(null);
export const useSession = () => useContext(SessionContext);

const NAV = [
  { href: "/", label: "Aujourd'hui", exact: true },
  { href: "/assistant", label: "Assistant" },
  { href: "/documents", label: "Documents" },
  { href: "/workflows", label: "Workflows" },
];

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    rkjo.session().then(setSession).catch(() => {});
  }, []);

  const nav = session?.role === "admin" ? [...NAV, { href: "/admin/keys", label: "Apps & clés API" }] : NAV;
  const isActive = (href: string, exact?: boolean) => (exact ? pathname === href : pathname.startsWith(href));
  const displayName = session?.user.name ?? session?.user.email ?? session?.user.sub ?? "…";

  return (
    <SessionContext.Provider value={session}>
      <div className="flex min-h-screen flex-col bg-zinc-50 text-zinc-900 md:flex-row">
        <aside className="border-b border-zinc-200 bg-white md:sticky md:top-0 md:flex md:h-screen md:w-60 md:flex-col md:border-r md:border-b-0">
          <div className="flex items-center justify-between px-5 py-4">
            <Link href="/" className="flex items-center gap-2">
              <span className="grid h-8 w-8 place-items-center rounded-lg bg-zinc-900 text-sm font-bold text-white">R</span>
              <span className="text-sm font-semibold">RKJO</span>
            </Link>
            <button
              type="button"
              className="rounded-md px-2 py-1 text-sm text-zinc-600 md:hidden"
              onClick={() => setMenuOpen((open) => !open)}
              aria-expanded={menuOpen}
            >
              Menu
            </button>
          </div>
          <nav className={`${menuOpen ? "block" : "hidden"} px-3 pb-3 md:block md:flex-1`}>
            {nav.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMenuOpen(false)}
                className={`mb-1 block rounded-lg px-3 py-2 text-sm ${
                  isActive(item.href, item.exact) ? "bg-zinc-100 font-medium text-zinc-900" : "text-zinc-600 hover:bg-zinc-50"
                }`}
              >
                {item.label}
              </Link>
            ))}
          </nav>
          <div className={`${menuOpen ? "block" : "hidden"} border-t border-zinc-200 px-5 py-4 md:block`}>
            <p className="truncate text-sm font-medium" title={displayName}>
              {displayName}
            </p>
            <p className="truncate text-xs text-zinc-500">
              {[session?.role, session?.tenant_id].filter(Boolean).join(" · ") || " "}
            </p>
            <form action="/auth/logout" method="post" className="mt-3">
              <button type="submit" className="text-xs font-medium text-zinc-600 hover:text-zinc-900">
                Se déconnecter
              </button>
            </form>
          </div>
        </aside>
        <main className="min-w-0 flex-1 px-4 py-6 md:px-10 md:py-10">
          <div className="mx-auto max-w-5xl">{children}</div>
        </main>
      </div>
    </SessionContext.Provider>
  );
}
