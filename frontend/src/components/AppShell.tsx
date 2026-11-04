// App shell: on every signed-in page, checks the token, loads the user from GET /me, and shows the top bar.
// /login and /demo/* render without the shell. Pages read the signed-in user with useUser().
"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { api, errorMessage, getToken, type User } from "@/lib/api";
import TopBar from "./TopBar";
import { ErrorNote } from "./ui";

const UserContext = createContext<User | null>(null);

/** The signed-in user. Only call it inside pages rendered by AppShell (all pages except /login and /demo). */
export function useUser(): User {
  const user = useContext(UserContext);
  if (user === null) {
    throw new Error("useUser() called outside a signed-in page");
  }
  return user;
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const isPublicPage = pathname === "/login" || pathname.startsWith("/demo/");
  // remember which token the loaded user belongs to, so a new sign-in never shows the previous user
  const [loaded, setLoaded] = useState<{ token: string; user: User } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (isPublicPage) {
      return;
    }
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    api
      .me()
      .then((user) => setLoaded({ token, user }))
      .catch((caught) => setError(errorMessage(caught)));
  }, [isPublicPage, router]);

  if (isPublicPage) {
    return <>{children}</>;
  }

  const user = loaded !== null && loaded.token === getToken() ? loaded.user : null;
  if (user === null) {
    return (
      <main className="mx-auto w-full max-w-6xl p-4">
        {error ? <ErrorNote message={error} /> : <p className="text-sm text-muted">Loading your profile...</p>}
      </main>
    );
  }

  return (
    <UserContext.Provider value={user}>
      <TopBar user={user} onSignOut={() => setLoaded(null)} />
      <main className="mx-auto w-full max-w-6xl flex-1 p-4">{children}</main>
    </UserContext.Provider>
  );
}
