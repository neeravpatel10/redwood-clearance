// /dataset: what is in the index. Stat cards, documents per source (plain-div bar chart), chunks per
// department x access level, question types, and sample documents (permission-filtered for the signed-in user).
"use client";

import { useEffect, useState } from "react";
import { api, errorMessage, type DatasetStats, type SampleDoc } from "@/lib/api";
import { AccessBadge, Card, ErrorNote, PageTitle, Skeleton, SourceLabel, StatCard } from "@/components/ui";

const SOURCES = ["slack", "gmail", "linear", "google_drive", "hubspot", "fireflies", "github", "jira", "confluence"];
const LEVELS = ["public", "internal", "confidential", "restricted"];

function sumValues(record: Record<string, number>): number {
  let total = 0;
  for (const value of Object.values(record)) {
    total += value;
  }
  return total;
}

function BarChart({ counts }: { counts: Record<string, number> }) {
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  let max = 1;
  for (const [, value] of entries) {
    max = Math.max(max, value);
  }
  return (
    <ul className="space-y-1.5 text-sm">
      {entries.map(([name, value]) => (
        <li key={name} className="grid grid-cols-[6.5rem_minmax(0,1fr)_3.5rem] items-center gap-2">
          <span className="truncate font-mono text-xs">{name}</span>
          <span className="h-4 rounded bg-accent" style={{ width: `${(value / max) * 100}%` }} />
          <span className="text-right font-mono text-xs">{value.toLocaleString()}</span>
        </li>
      ))}
    </ul>
  );
}

/** department x access level table built from the flat by_department_level rows */
function DepartmentTable({ rows }: { rows: DatasetStats["by_department_level"] }) {
  const cells: Record<string, Record<string, number>> = {};
  for (const row of rows) {
    if (!cells[row.department]) {
      cells[row.department] = {};
    }
    cells[row.department][row.access_level] = row.chunks;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left">
            <th className="p-1.5 text-xs uppercase text-muted">Department</th>
            {LEVELS.map((level) => (
              <th key={level} className="p-1.5 text-right">
                <AccessBadge level={level} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Object.keys(cells).sort().map((department) => (
            <tr key={department} className="border-t border-line">
              <td className="p-1.5">{department}</td>
              {LEVELS.map((level) => (
                <td key={level} className="p-1.5 text-right font-mono">
                  {cells[department][level] ? cells[department][level].toLocaleString() : "-"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SampleDocuments() {
  const [source, setSource] = useState("slack");
  const [docs, setDocs] = useState<SampleDoc[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .datasetSample(source)
      .then((result) => {
        setDocs(result);
        setError(null);
      })
      .catch((caught) => setError(errorMessage(caught)));
  }, [source]);

  return (
    <Card>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">Sample documents you may see</h2>
        <select
          value={source}
          onChange={(e) => setSource(e.target.value)}
          className="rounded border border-line bg-bg px-2 py-1 text-sm"
          aria-label="Source"
        >
          {SOURCES.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </div>
      {error ? <ErrorNote message={error} /> : null}
      {docs === null && !error ? <Skeleton /> : null}
      {docs !== null && docs.length === 0 ? <p className="text-sm text-muted">No visible documents.</p> : null}
      <ul className="space-y-2">
        {(docs || []).map((doc) => (
          <li key={doc.doc_id} className="rounded border border-line p-3">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="min-w-0 break-words font-medium">{doc.title}</span>
              <SourceLabel source={doc.source} />
              <AccessBadge level={doc.access_level} />
            </div>
            <div className="mt-1 text-xs text-muted">
              {doc.department}
              {doc.account ? ` · account: ${doc.account}` : ""} · {doc.timestamp.slice(0, 10)} ·{" "}
              <span className="font-mono">{doc.doc_id}</span>
            </div>
            <p className="mt-2 line-clamp-4 whitespace-pre-wrap break-words text-sm">{doc.preview}</p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export default function DatasetPage() {
  const [stats, setStats] = useState<DatasetStats | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.datasetStats().then(setStats).catch((caught) => setError(errorMessage(caught)));
  }, []);

  return (
    <>
      <PageTitle title="Dataset" subtitle="EnterpriseRAG-Bench slice: what was indexed and how it was labelled." />
      {error ? <ErrorNote message={error} /> : null}
      {stats === null && !error ? (
        <div className="grid gap-3 sm:grid-cols-4">
          <Skeleton />
          <Skeleton />
          <Skeleton />
          <Skeleton />
        </div>
      ) : null}
      {stats !== null ? (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatCard label="Documents" value={stats.documents.toLocaleString()} />
            <StatCard label="Chunks" value={stats.chunks.toLocaleString()} />
            <StatCard label="Questions" value={sumValues(stats.questions_by_type).toLocaleString()} />
            <StatCard label="Accounts" value={stats.accounts.toLocaleString()} />
          </div>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card>
              <h2 className="mb-3 font-semibold">Documents per source</h2>
              <BarChart counts={stats.by_source} />
              <h3 className="mb-2 mt-4 text-sm font-semibold">Why each document is in the slice</h3>
              <BarChart counts={stats.by_why} />
            </Card>
            <Card>
              <h2 className="mb-3 font-semibold">Chunks per department and access level</h2>
              <DepartmentTable rows={stats.by_department_level} />
            </Card>
          </div>
          <Card>
            <h2 className="mb-3 font-semibold">Question types</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <tbody>
                  {Object.entries(stats.questions_by_type).map(([type, count]) => (
                    <tr key={type} className="border-t border-line first:border-t-0">
                      <td className="p-1.5 font-mono text-xs">{type}</td>
                      <td className="p-1.5 text-right font-mono">{count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
          <SampleDocuments />
        </div>
      ) : null}
    </>
  );
}
