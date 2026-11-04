// /traces/[id]: one stored trace: the question, every stage as a vertical timeline with its full data, and the answer.
"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, errorMessage, type TraceDetail } from "@/lib/api";
import AnswerCard from "@/components/AnswerCard";
import { StageRow } from "@/components/TracePanel";
import { Card, ErrorNote, PageTitle, Skeleton } from "@/components/ui";

export default function TraceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [trace, setTrace] = useState<TraceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.trace(id).then(setTrace).catch((caught) => setError(errorMessage(caught)));
  }, [id]);

  return (
    <>
      <Link href="/traces" className="text-sm text-accent-text underline">
        All traces
      </Link>
      <PageTitle title="Trace" subtitle={id} />
      {error ? <ErrorNote message={error} /> : null}
      {trace === null && !error ? <Skeleton className="h-64" /> : null}
      {trace !== null ? (
        <div className="space-y-4">
          <Card>
            <p className="font-medium">{trace.question}</p>
            <p className="mt-1 text-xs text-muted">
              {trace.user} · {trace.time} · {trace.total_ms} ms · {trace.not_found ? "refused" : "answered"}
            </p>
          </Card>
          <ol className="relative space-y-2 border-l-2 border-line pl-4">
            {(trace.stages || []).map((stage, index) => (
              <StageRow key={index} stage={stage} startOpen />
            ))}
          </ol>
          {trace.answer ? <AnswerCard answer={trace.answer} /> : null}
        </div>
      ) : null}
    </>
  );
}
