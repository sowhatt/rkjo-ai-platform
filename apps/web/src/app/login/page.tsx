const ERRORS: Record<string, string> = {
  denied: "La connexion a été refusée par le fournisseur d'identité.",
  state: "La tentative de connexion a expiré. Réessaie.",
  exchange: "Impossible de finaliser la connexion. Réessaie ou contacte un administrateur.",
  unavailable: "Le fournisseur d'identité est injoignable ou mal configuré.",
};

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string; returnTo?: string; logout?: string }>;
}) {
  const { error, returnTo, logout } = await searchParams;
  const href = `/auth/login${returnTo ? `?returnTo=${encodeURIComponent(returnTo)}` : ""}`;
  return (
    <main className="grid min-h-screen place-items-center bg-zinc-50 px-4">
      <div className="w-full max-w-sm rounded-2xl border border-zinc-200 bg-white p-8 shadow-sm">
        <span className="grid h-10 w-10 place-items-center rounded-xl bg-zinc-900 font-bold text-white">R</span>
        <h1 className="mt-6 text-xl font-semibold text-zinc-900">Connexion à RKJO</h1>
        <p className="mt-2 text-sm text-zinc-500">Utilise le compte de ton organisation.</p>
        {logout && !error && (
          <p className="mt-4 rounded-lg bg-zinc-100 px-3 py-2 text-sm text-zinc-700">Tu es déconnecté.</p>
        )}
        {error && (
          <p role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            {ERRORS[error] ?? ERRORS.exchange}
          </p>
        )}
        {/* A plain link: /auth/login is a server redirect to the identity provider. */}
        <a
          href={href}
          className="mt-6 flex w-full items-center justify-center rounded-lg bg-zinc-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-zinc-800"
        >
          Se connecter
        </a>
      </div>
    </main>
  );
}
