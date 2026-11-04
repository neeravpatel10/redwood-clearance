// /admin (admins only, others are sent to /chat): customer accounts and their owners, reassign one, or reset all.
// A reassignment changes what the new and old owner may see on their very next question.
"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useUser } from "@/components/AppShell";
import { api, errorMessage, type AccountOwner } from "@/lib/api";
import { Card, ErrorNote, PageTitle, Skeleton } from "@/components/ui";

// persona keys (backend/app/users.json); `owner` and `to_user` use these keys
const PERSONAS = ["engineer", "support", "ae", "vp", "contractor"];

export default function AdminPage() {
  const user = useUser();
  const router = useRouter();
  const [accounts, setAccounts] = useState<AccountOwner[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [account, setAccount] = useState("");
  const [toUser, setToUser] = useState("vp");
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!user.is_admin) {
      router.replace("/chat");
      return;
    }
    api.adminAccounts().then(setAccounts).catch((caught) => setError(errorMessage(caught)));
  }, [user.is_admin, router]);

  if (!user.is_admin) {
    return null;
  }

  // ⚠️ default the select to the first account without an effect, so the form is valid before the user touches it
  const selectedAccount = account || (accounts && accounts.length > 0 ? accounts[0].account : "");

  async function run(action: () => Promise<AccountOwner[]>, done: string) {
    setError(null);
    setMessage(null);
    try {
      setAccounts(await action());
      setMessage(done);
    } catch (caught) {
      setError(errorMessage(caught));
    }
  }

  return (
    <>
      <PageTitle title="Admin" subtitle="Account assignments. Changes apply on the next question; no restart needed." />
      {error ? <ErrorNote message={error} /> : null}
      {message ? (
        <p role="status" className="mb-4 text-sm text-green-700 dark:text-green-400">
          {message}
        </p>
      ) : null}
      {accounts === null && !error ? <Skeleton className="h-48" /> : null}
      {accounts !== null ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase text-muted">
                <tr>
                  <th className="p-1.5">Account</th>
                  <th className="p-1.5">Owner</th>
                </tr>
              </thead>
              <tbody>
                {accounts.map((row) => (
                  <tr key={row.account} className="border-t border-line">
                    <td className="p-1.5">{row.account}</td>
                    <td className="p-1.5 font-mono">{row.owner}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          <Card className="space-y-3 self-start">
            <h2 className="font-semibold">Reassign an account</h2>
            <label className="block text-sm">
              Account
              <select
                value={selectedAccount}
                onChange={(e) => setAccount(e.target.value)}
                className="mt-1 w-full rounded border border-line bg-bg px-2 py-1.5"
              >
                {accounts.map((row) => (
                  <option key={row.account} value={row.account}>
                    {row.account}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-sm">
              New owner
              <select
                value={toUser}
                onChange={(e) => setToUser(e.target.value)}
                className="mt-1 w-full rounded border border-line bg-bg px-2 py-1.5"
              >
                {PERSONAS.map((key) => (
                  <option key={key} value={key}>
                    {key}
                  </option>
                ))}
              </select>
            </label>
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => run(() => api.adminReassign(selectedAccount, toUser), `${selectedAccount} now belongs to ${toUser}.`)}
                disabled={selectedAccount === ""}
                className="rounded bg-accent px-4 py-2 font-medium text-white disabled:opacity-60"
              >
                Save
              </button>
              <button
                onClick={() => run(() => api.adminReset(), "Assignments reset to the defaults from users.json.")}
                className="rounded border border-line px-4 py-2 hover:bg-accent-soft"
              >
                Reset to defaults
              </button>
            </div>
          </Card>
        </div>
      ) : null}
    </>
  );
}
