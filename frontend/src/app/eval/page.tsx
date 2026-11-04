// /eval: results of eval/run_eval.py (GET /eval). Retrieval before/after rerank, per question type, the permission
// leak matrix (total leaks shown big, green when 0), answer quality and latency per stage.
"use client";

import { useEffect, useState } from "react";
import { api, ApiError, errorMessage, type EvalResults } from "@/lib/api";
import { Card, ErrorNote, PageTitle, percent, Skeleton, StatCard } from "@/components/ui";

const RETRIEVAL_KEYS = ["hit@1", "hit@5", "hit@10", "recall@10", "mrr"];

export default function EvalPage() {
  const [results, setResults] = useState<EvalResults | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .evalResults()
      .then(setResults)
      .catch((caught) => {
        if (caught instanceof ApiError && caught.status === 404) {
          setError("No eval results yet. Run python eval/run_eval.py from the repo root, then reload.");
        } else {
          setError(errorMessage(caught));
        }
      });
  }, []);

  if (error) {
    return (
      <>
        <PageTitle title="Eval" />
        <ErrorNote message={error} />
      </>
    );
  }
  if (results === null) {
    return (
      <>
        <PageTitle title="Eval" />
        <div className="grid gap-3 sm:grid-cols-3">
          <Skeleton />
          <Skeleton />
          <Skeleton />
        </div>
      </>
    );
  }

  const { retrieval, permissions, answers, latency_ms } = results;
  const leaksOk = permissions.total_leaks === 0;
  const stageNames = Object.keys(latency_ms.p50);

  return (
    <div className="space-y-4">
      <PageTitle
        title="Eval"
        subtitle={`${results.questions} questions · run at ${results.run_at} · no-answer threshold ${results.no_answer_threshold}`}
      />

      {results.status ? (
        <div className="rounded-md border border-amber-400 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100">
          {results.status}
        </div>
      ) : null}

      <Card className={leaksOk ? "border-green-400 dark:border-green-700" : "border-red-500"}>
        <div className="flex flex-wrap items-center gap-4">
          <div
            className={
              "text-6xl font-bold " + (leaksOk ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400")
            }
          >
            {permissions.total_leaks}
          </div>
          <div>
            <div className="font-semibold">permission leaks</div>
            <div className="text-sm text-muted">
              chunks sent to the model that the user may not see, over every user x every question (target 0)
            </div>
          </div>
        </div>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-muted">
              <tr>
                <th className="p-1.5">User</th>
                <th className="p-1.5 text-right">Questions</th>
                <th className="p-1.5 text-right">Leaks</th>
                <th className="p-1.5 text-right">Answered</th>
                <th className="p-1.5 text-right">Refused</th>
                <th className="p-1.5 text-right">Matches expected</th>
              </tr>
            </thead>
            <tbody>
              {permissions.matrix.map((row) => (
                <tr key={row.user} className="border-t border-line">
                  <td className="p-1.5">{row.user}</td>
                  <td className="p-1.5 text-right font-mono">{row.questions}</td>
                  <td className={"p-1.5 text-right font-mono " + (row.leaks === 0 ? "" : "font-bold text-red-600")}>
                    {row.leaks}
                  </td>
                  <td className="p-1.5 text-right font-mono">{row.answered}</td>
                  <td className="p-1.5 text-right font-mono">{row.refused}</td>
                  <td className="p-1.5 text-right font-mono">
                    {row.matches_expected} ({percent(row.matches_expected / Math.max(row.questions, 1))})
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <h2 className="font-semibold">Retrieval (as vp, answerable questions)</h2>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {RETRIEVAL_KEYS.map((key) => (
          <StatCard
            key={key}
            label={key}
            value={key === "mrr" ? (retrieval.overall[key] ?? 0).toFixed(3) : percent(retrieval.overall[key])}
            hint={`before rerank: ${key === "mrr" ? (retrieval.before_rerank[key] ?? 0).toFixed(3) : percent(retrieval.before_rerank[key])}`}
          />
        ))}
      </div>
      <Card className="overflow-x-auto">
        <h3 className="mb-2 text-sm font-semibold">Per question type</h3>
        <table className="w-full text-sm">
          <thead className="text-left text-xs uppercase text-muted">
            <tr>
              <th className="p-1.5">Type</th>
              {RETRIEVAL_KEYS.map((key) => (
                <th key={key} className="p-1.5 text-right">
                  {key}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.entries(retrieval.by_type).map(([type, metrics]) => (
              <tr key={type} className="border-t border-line">
                <td className="p-1.5 font-mono text-xs">{type}</td>
                {RETRIEVAL_KEYS.map((key) => (
                  <td key={key} className="p-1.5 text-right font-mono">
                    {key === "mrr" ? (metrics[key] ?? 0).toFixed(3) : percent(metrics[key])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <h2 className="font-semibold">
        {answers.sample === 0
          ? "Answers: still running (the eval writes them when the answer phase finishes)"
          : `Answers (sample of ${answers.sample}, as vp${answers.completed != null ? `, ${answers.completed} completed` : ""})`}
      </h2>
      {answers.models_used ? (
        <p className="text-sm text-muted">
          Answered by{" "}
          {Object.entries(answers.models_used)
            .map(([name, count]) => `${name} (${count})`)
            .join(", ")}
          {answers.judge ? `; judged by ${answers.judge}` : ""}
        </p>
      ) : null}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <StatCard label="Fact coverage" value={percent(answers.fact_coverage)} hint="judged by an LLM against the expected answer facts" />
        <StatCard label="Valid citations" value={percent(answers.valid_citations)} hint="cited ids that were in the context" />
        <StatCard label="Refusal on not-found" value={percent(answers.refusal_on_not_found)} hint="target at least 80%" />
      </div>
      {Object.keys(answers.by_type || {}).length > 0 ? (
        <Card className="overflow-x-auto">
          <h3 className="mb-2 text-sm font-semibold">Answer metrics per type</h3>
          <table className="w-full text-sm">
            <tbody>
              {Object.entries(answers.by_type).map(([type, metrics]) => (
                <tr key={type} className="border-t border-line first:border-t-0">
                  <td className="p-1.5 font-mono text-xs">{type}</td>
                  <td className="p-1.5 text-right font-mono text-xs">
                    {Object.entries(metrics)
                      .map(([name, value]) => (name === "questions" ? `${name} ${value}` : `${name} ${percent(value)}`))
                      .join(" · ")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      ) : null}

      <Card className="overflow-x-auto">
        <h2 className="mb-2 font-semibold">Latency per stage (ms)</h2>
        <table className="w-full text-sm">
          <thead className="text-left text-xs uppercase text-muted">
            <tr>
              <th className="p-1.5">Stage</th>
              <th className="p-1.5 text-right">p50</th>
              <th className="p-1.5 text-right">p95</th>
            </tr>
          </thead>
          <tbody>
            {stageNames.map((stage) => (
              <tr key={stage} className="border-t border-line">
                <td className="p-1.5">{stage}</td>
                <td className="p-1.5 text-right font-mono">{latency_ms.p50[stage]}</td>
                <td className="p-1.5 text-right font-mono">{latency_ms.p95[stage] ?? "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
