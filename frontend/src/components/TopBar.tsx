// Top bar: product name, page nav (Admin only for admins), the signed-in user chip and Sign out.
"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { clearToken, type User } from "@/lib/api";

const NAV = [
  { href: "/chat", label: "Chat" },
  { href: "/traces", label: "Traces" },
  { href: "/dataset", label: "Dataset" },
  { href: "/eval", label: "Eval" },
  { href: "/architecture", label: "Architecture" },
];

export default function TopBar({ user, onSignOut }: { user: User; onSignOut: () => void }) {
  const pathname = usePathname();
  const router = useRouter();

  const items = [...NAV];
  if (user.is_admin) {
    items.push({ href: "/admin", label: "Admin" });
  }

  function signOut() {
    clearToken();
    onSignOut();
    router.push("/login");
  }

  return (
    <header className="border-b border-line bg-card">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
        <Link href="/chat" className="font-semibold text-accent-text">
          Redwood Clearance
        </Link>
        <nav className="flex flex-wrap gap-1 text-sm">
          {items.map((item) => {
            const active = pathname === item.href || pathname.startsWith(item.href + "/");
            return (
              <Link
                key={item.href}
                href={item.href}
                className={
                  "rounded px-2 py-1 " + (active ? "bg-accent-soft font-medium text-accent-text" : "hover:bg-accent-soft")
                }
              >
                {item.label}
              </Link>
            );
          })}
        </nav>
        <div className="ml-auto flex items-center gap-3 text-sm">
          <div className="text-right leading-tight">
            <div className="font-medium">{user.display_name}</div>
            <div className="text-xs text-muted">
              {user.role} · clearance: {user.clearance}
            </div>
          </div>
          <button onClick={signOut} className="rounded border border-line px-2 py-1 hover:bg-accent-soft">
            Sign out
          </button>
        </div>
      </div>
    </header>
  );
}
