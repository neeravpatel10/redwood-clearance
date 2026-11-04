// The answer: confidential warning banner, answer text with clickable [1] [2] citation chips, numbered source
// cards (title, source, access-level badge, department/account, date, expandable snippet), or the refusal state.
"use client";

import { useState } from "react";
import type { AnswerEvent, Source } from "@/lib/api";
import { AccessBadge, Card, SourceLabel } from "./ui";

const REFUSAL = "I don't know based on the documents you can access.";

/** Split "text [1] more [2]" into text parts and citation numbers. EXAMPLE: "a [1] b" -> ["a ", 1, " b"] */
function splitCitations(answer: string): (string | number)[] {
  const parts: (string | number)[] = [];
  const pieces = answer.split(/\[(\d+)\]/);
  for (let i = 0; i < pieces.length; i++) {
    // split with a capture group puts the captured numbers at the odd positions
    if (i % 2 === 1) {
      parts.push(Number(pieces[i]));
    } else if (pieces[i] !== "") {
      parts.push(pieces[i]);
    }
  }
  return parts;
}

function SourceCard({ source }: { source: Source }) {
  const [open, setOpen] = useState(false);
  return (
    <li id={`source-${source.n}`} className="scroll-mt-4 rounded border border-line p-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold text-white">
          {source.n}
        </span>
        <span className="min-w-0 break-words font-medium">{source.title}</span>
        <SourceLabel source={source.source} />
        <AccessBadge level={source.access_level} />
      </div>
      <div className="mt-1 text-xs text-muted">
        {source.account ? `account: ${source.account} · ` : ""}
        {source.timestamp ? source.timestamp.slice(0, 10) : ""} · <span className="break-all font-mono">{source.chunk_id}</span>
      </div>
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className={"mt-2 block w-full text-left text-sm " + (open ? "whitespace-pre-wrap" : "line-clamp-2")}
      >
        {source.snippet}
      </button>
    </li>
  );
}

export default function AnswerCard({ answer }: { answer: AnswerEvent }) {
  if (answer.not_found) {
    return (
      <Card className="bg-stone-100 dark:bg-stone-800/50">
        <p className="text-muted">{answer.answer || REFUSAL}</p>
      </Card>
    );
  }

  return (
    <Card>
      {answer.warning ? (
        <div role="alert" className="mb-3 rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200">
          ⚠ {answer.warning}
        </div>
      ) : null}
      <p className="leading-relaxed">
        {splitCitations(answer.answer).map((part, index) =>
          typeof part === "number" ? (
            <a
              key={index}
              href={`#source-${part}`}
              className="mx-0.5 rounded bg-accent-soft px-1 text-xs font-semibold text-accent-text"
            >
              [{part}]
            </a>
          ) : (
            <span key={index}>{part}</span>
          ),
        )}
      </p>
      {answer.sources.length > 0 ? (
        <>
          <h3 className="mb-2 mt-4 text-sm font-semibold">Sources</h3>
          <ol className="space-y-2">
            {answer.sources.map((source) => (
              <SourceCard key={source.chunk_id} source={source} />
            ))}
          </ol>
        </>
      ) : null}
      <p className="mt-3 text-xs text-muted">answered in {answer.timings.total_ms} ms</p>
    </Card>
  );
}
