// /login: username + password form (error on 401) and, in demo mode, one-click demo links per persona.
"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, errorMessage, setToken, type DemoPersona } from "@/lib/api";
import { Card, ErrorNote } from "@/components/ui";

export default function LoginPage() {
  const router = useRouter();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [demo, setDemo] = useState<DemoPersona[]>([]);

  useEffect(() => {
    // empty list unless the backend runs with DEMO_MODE=true; a failure just hides the section
    api.demoPersonas().then(setDemo).catch(() => setDemo([]));
  }, []);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await api.login(username, password);
      setToken(result.token);
      // ⚠️ the password stays only in this component's state; it is never stored
      router.push("/chat");
    } catch (caught) {
      setError(errorMessage(caught));
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto w-full max-w-md p-4 pt-12">
      <h1 className="mb-1 text-2xl font-semibold text-accent-text">Redwood Clearance</h1>
      <p className="mb-6 text-sm text-muted">Ask the company knowledge base. You only see what your role may see.</p>
      <Card>
        <form onSubmit={submit} className="space-y-3">
          {error ? <ErrorNote message={error} /> : null}
          <label className="block text-sm">
            Username
            <input
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              autoComplete="username"
              required
              className="mt-1 w-full rounded border border-line bg-bg px-2 py-1.5"
              placeholder="firstname.lastname"
            />
          </label>
          <label className="block text-sm">
            Password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              required
              className="mt-1 w-full rounded border border-line bg-bg px-2 py-1.5"
            />
          </label>
          <button
            type="submit"
            disabled={busy}
            className="w-full rounded bg-accent px-3 py-2 font-medium text-white disabled:opacity-60"
          >
            {busy ? "Signing in..." : "Sign in"}
          </button>
        </form>
      </Card>

      {demo.length > 0 ? (
        <Card className="mt-4">
          <h2 className="mb-1 text-sm font-semibold">Demo links</h2>
          <p className="mb-3 text-xs text-muted">One click signs you in as that persona (demo mode only).</p>
          <div className="grid gap-2 sm:grid-cols-2">
            {demo.map((persona) => (
              <Link
                key={persona.key}
                href={`/demo/${persona.key}`}
                className="rounded border border-line px-3 py-2 text-sm hover:bg-accent-soft"
              >
                <span className="block font-medium">{persona.role}</span>
                <span className="block text-xs text-muted">{persona.display_name}</span>
              </Link>
            ))}
          </div>
        </Card>
      ) : null}
    </main>
  );
}
