// Trace rows: one row per pipeline stage (filter, dense, sparse, rrf, rerank, gate, llm, checks...) with its ms and
// key numbers; click a row to see the full stage data (the filter JSON, the top chunk ids with scores).
// Used live on /chat (rows appear as SSE events arrive) and on /traces/[id] (all rows expanded).
"use client";

import { useState } from "react";
import type { StageEvent } from "@/lib/api";

const STAGE_TITLES: Record<string, string> = {
  auth: "Auth",
  filter: "Permission filter",
  dense: "Dense search (nomic)",
  sparse: "BM25 search",
  rrf: "RRF merge",
  rerank: "Rerank (MiniLM)",
  gate: "No-answer gate",
  llm: "LLM answer",
  checks: "Code checks",
  done: "Done",
};

type TopItem = { chunk_id: string; score: number };

/** One line of key numbers for a stage. EXAMPLE: dense {count: 30, top: [{score: 0.71}]} -> "30 hits, best 0.710" */
export function stageSummary(stage: StageEvent): string {
  const data = stage.data || {};
  const top = Array.isArray(data.top) ? (data.top as TopItem[]) : [];
  const best = top.length > 0 ? `, best ${Number(top[0].score).toFixed(3)}` : "";

  if (stage.stage === "filter") {
    return `filter built for ${String(data.user ?? "user")}, applied to both searches`;
  }
  if (stage.stage === "dense" || stage.stage === "sparse" || stage.stage === "rrf") {
    return `${String(data.count ?? top.length)} hits${best}`;
  }
  if (stage.stage === "rerank") {
    return `kept ${String(data.count ?? top.length)}${best}`;
  }
  if (stage.stage === "gate") {
    return `best ${String(data.best)} vs threshold ${String(data.threshold)}: ${data.passed ? "passed" : "refuse"}`;
  }
  if (stage.stage === "llm") {
    const fallback = data.fallback ? " (Gemini failed, local fallback)" : "";
    return `${String(data.model ?? "")}${fallback}, prompt ${String(data.prompt_chars ?? "?")} chars`;
  }
  if (stage.stage === "checks") {
    const dropped = Array.isArray(data.dropped_citations) ? data.dropped_citations.length : 0;
    return `${dropped} citations dropped, ${String(data.policy_violations ?? 0)} policy violations`;
  }
  return Object.keys(data).join(", ");
}

export function StageRow({ stage, startOpen = false }: { stage: StageEvent; startOpen?: boolean }) {
  const [open, setOpen] = useState(startOpen);
  const top = Array.isArray(stage.data?.top) ? (stage.data.top as TopItem[]) : [];

  return (
    <li className="rounded border border-line">
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex w-full items-start gap-2 p-2 text-left text-sm hover:bg-accent-soft"
      >
        <span className="mt-0.5 text-green-600 dark:text-green-400" aria-hidden>
          ✓
        </span>
        <span className="min-w-0 flex-1">
          <span className="font-medium">{STAGE_TITLES[stage.stage] || stage.stage}</span>
          <span className="block break-words text-xs text-muted">{stageSummary(stage)}</span>
        </span>
        <span className="shrink-0 font-mono text-xs text-muted">{stage.ms} ms</span>
      </button>
      {open ? (
        <div className="border-t border-line p-2 text-xs">
          {top.length > 0 ? (
            <table className="mb-2 w-full font-mono">
              <tbody>
                {top.map((item) => (
                  <tr key={item.chunk_id}>
                    <td className="break-all pr-2">{item.chunk_id}</td>
                    <td className="text-right">{Number(item.score).toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <pre className="whitespace-pre-wrap break-all font-mono">{JSON.stringify(stage.data, null, 2)}</pre>
        </div>
      ) : null}
    </li>
  );
}

export default function TracePanel({ stages, running }: { stages: StageEvent[]; running: boolean }) {
  return (
    <ol className="space-y-2">
      {stages.map((stage, index) => (
        <StageRow key={index} stage={stage} />
      ))}
      {running ? (
        <li className="animate-pulse rounded border border-dashed border-line p-2 text-sm text-muted">
          waiting for the next stage...
        </li>
      ) : null}
    </ol>
  );
}
