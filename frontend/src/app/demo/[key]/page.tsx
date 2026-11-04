// /demo/[key]: signs in as a demo persona with POST /auth/demo/{key}, stores the token, opens /chat.
// Shows an error when the backend is not in demo mode (404).
"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { api, ApiError, errorMessage, setToken } from "@/lib/api";
import { ErrorNote } from "@/components/ui";

export default function DemoLoginPage() {
  const { key } = useParams<{ key: string }>();
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .demoLogin(key)
      .then((result) => {
        setToken(result.token);
        router.replace("/chat");
      })
      .catch((caught) => {
        if (caught instanceof ApiError && caught.status === 404) {
          setError(`Demo sign-in for "${key}" is not available (is DEMO_MODE=true on the backend?).`);
        } else {
          setError(errorMessage(caught));
        }
      });
  }, [key, router]);

  return (
    <main className="mx-auto w-full max-w-md p-4 pt-12">
      {error ? (
        <>
          <ErrorNote message={error} />
          <Link href="/login" className="text-sm text-accent-text underline">
            Back to sign in
          </Link>
        </>
      ) : (
        <p className="text-sm text-muted">Signing in as {key}...</p>
      )}
    </main>
  );
}
