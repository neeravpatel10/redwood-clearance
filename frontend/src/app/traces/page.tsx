// /traces: the signed-in user's recent questions (admins see everyone's). Click a row to open the full trace.
"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, errorMessage, type TraceSummary } from "@/lib/api";
import { Card, ErrorNote, PageTitle, Skeleton } from "@/components/ui";

export default function TracesPage() {
  const [traces, setTraces] = useState<TraceSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.traces().then(setTraces).catch((caught) => setError(errorMessage(caught)));
  }, []);

  return (
    <>
      <PageTitle title="Traces" subtitle="Last 50 questions with timings. Click one to see every stage." />
      {error ? <ErrorNote message={error} /> : null}
      {traces === null && !error ? <Skeleton /> : null}
      {traces !== null && traces.length === 0 ? <p className="text-sm text-muted">No questions asked yet.</p> : null}
      {traces !== null && traces.length > 0 ? (
        <Card className="overflow-x-auto p-0">
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-muted">
              <tr>
                <th className="p-2">Time</th>
                <th className="p-2">User</th>
                <th className="p-2">Question</th>
                <th className="p-2 text-right">Total ms</th>
                <th className="p-2">Result</th>
              </tr>
            </thead>
            <tbody>
              {traces.map((trace) => (
                <tr key={trace.trace_id} className="border-t border-line hover:bg-accent-soft">
                  <td className="whitespace-nowrap p-2 font-mono text-xs">{trace.time.replace("T", " ").slice(0, 19)}</td>
                  <td className="p-2">{trace.user}</td>
                  <td className="min-w-48 p-2">
                    <Link href={`/traces/${trace.trace_id}`} className="text-accent-text underline">
                      {trace.question}
                    </Link>
                  </td>
                  <td className="p-2 text-right font-mono">{trace.total_ms}</td>
                  <td className="p-2">{trace.not_found ? "refused" : "answered"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      ) : null}
    </>
  );
}
