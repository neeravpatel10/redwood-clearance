// Small shared UI pieces: card, page title, error note, loading skeleton, stat card, access-level badge, source label.

import type { AccessLevel } from "@/lib/api";

export function Card({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <section className={"rounded-lg border border-line bg-card p-4 " + className}>{children}</section>;
}

export function PageTitle({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div className="mb-4">
      <h1 className="text-xl font-semibold">{title}</h1>
      {subtitle ? <p className="text-sm text-muted">{subtitle}</p> : null}
    </div>
  );
}

/** Errors (403, network, 404...) shown in place. 401 never gets here: api.ts redirects to /login. */
export function ErrorNote({ message }: { message: string }) {
  return (
    <div role="alert" className="mb-4 rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-200">
      {message}
    </div>
  );
}

export function Skeleton({ className = "h-24" }: { className?: string }) {
  return <div className={"animate-pulse rounded-lg bg-line " + className} />;
}

export function StatCard({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <Card>
      <div className="text-xs uppercase tracking-wide text-muted">{label}</div>
      <div className="mt-1 text-2xl font-semibold">{value}</div>
      {hint ? <div className="mt-1 text-xs text-muted">{hint}</div> : null}
    </Card>
  );
}

const BADGE_COLOURS: Record<string, string> = {
  public: "bg-green-100 text-green-800 dark:bg-green-900/40 dark:text-green-300",
  internal: "bg-slate-200 text-slate-800 dark:bg-slate-700/60 dark:text-slate-200",
  confidential: "bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-300",
  restricted: "bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300",
};

export function AccessBadge({ level }: { level: AccessLevel | string }) {
  const colours = BADGE_COLOURS[level] || BADGE_COLOURS.internal;
  return <span className={"rounded px-1.5 py-0.5 text-xs font-medium " + colours}>{level}</span>;
}

/** Source system label (slack, gmail, ...) as a small outlined chip. */
export function SourceLabel({ source }: { source: string }) {
  return <span className="rounded border border-line px-1.5 py-0.5 font-mono text-xs">{source}</span>;
}

/** 0.4567 -> "45.7%" */
export function percent(value: number | null | undefined): string {
  if (value === undefined || value === null) {
    return "-";
  }
  return (value * 100).toFixed(1) + "%";
}
