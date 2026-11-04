// Dev-only fake backend for NEXT_PUBLIC_MOCK=1. Returns real Response objects shaped exactly like
// docs/05_api_spec.md, so every page (and the SSE parser) runs the same code path as against FastAPI.
//
// It is NOT the permission rule: the real one lives in backend/app/policy.py. The mock only fakes plausible outcomes:
//   - a "not_found" example question, or an account question from someone outside the account team -> refusal
//   - an account question from the account team (ae, vp) -> answer with the confidential banner
//   - anything else -> an internal answer with two sources
//
// EXAMPLE: mockFetch("/auth/login", {method: "POST", body: '{"username":"rachel.kim","password":"redwood-demo"}'})
//          -> 200 {"token": "mock.vp", "user": {...}}

import type {
  AccountOwner,
  AnswerEvent,
  DatasetStats,
  EvalResults,
  SampleDoc,
  Source,
  StageEvent,
  TraceDetail,
  User,
} from "./api";
import { EXAMPLE_QUESTIONS } from "./exampleQuestions";

const DEMO_PASSWORD = "redwood-demo";
const ACCOUNTS = ["Northbridge Bank", "Satellite Grove", "Birch Branch Apps", "Proxima Bank", "Acme AI"];

const USERS: Record<string, Omit<User, "accounts"> & { accounts: string[] | "*" }> = {
  engineer: {
    key: "engineer", username: "daniel.okafor", display_name: "Daniel Okafor", role: "Engineer",
    departments: ["engineering"], clearance: "confidential", accounts: [], is_admin: false,
  },
  support: {
    key: "support", username: "maya.lindqvist", display_name: "Maya Lindqvist", role: "Support agent",
    departments: ["support", "customer_success"], clearance: "confidential", accounts: [], is_admin: false,
  },
  ae: {
    key: "ae", username: "carlos.mendes", display_name: "Carlos Mendes", role: "Account executive",
    departments: ["sales", "customer_success"], clearance: "confidential", accounts: [], is_admin: false,
  },
  vp: {
    key: "vp", username: "rachel.kim", display_name: "Rachel Kim", role: "Sales VP",
    departments: ["sales", "customer_success", "leadership", "finance"], clearance: "restricted", accounts: "*",
    is_admin: true,
  },
  contractor: {
    key: "contractor", username: "sam.patel", display_name: "Sam Patel", role: "Contractor",
    departments: ["engineering"], clearance: "internal", accounts: [], is_admin: false,
  },
};

// account -> owner key; the admin page changes this (in memory, resets on reload)
let assignments: Record<string, string> = defaultAssignments();
const traces: TraceDetail[] = [];

function defaultAssignments(): Record<string, string> {
  const result: Record<string, string> = {};
  for (const account of ACCOUNTS) {
    result[account] = "ae";
  }
  return result;
}

function userFor(key: string): User {
  const base = USERS[key];
  if (base.accounts === "*") {
    return { ...base };
  }
  const accounts: string[] = [];
  for (const account of ACCOUNTS) {
    if (assignments[account] === key) {
      accounts.push(account);
    }
  }
  return { ...base, accounts };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** The persona key from "Bearer mock.<key>", or null. */
function keyFromHeaders(init: RequestInit): string | null {
  const headers = (init.headers || {}) as Record<string, string>;
  const auth = headers["Authorization"] || "";
  const key = auth.replace("Bearer mock.", "");
  if (auth.startsWith("Bearer mock.") && USERS[key]) {
    return key;
  }
  return null;
}

export async function mockFetch(path: string, init: RequestInit = {}): Promise<Response> {
  await sleep(150);
  const method = init.method || "GET";
  const body = init.body ? JSON.parse(String(init.body)) : {};
  const url = new URL(path, "http://mock");

  // ----- public endpoints -----
  if (url.pathname === "/health") {
    return json({ status: "ok", index: "redwood", chunks: 27412 });
  }
  if (url.pathname === "/auth/demo" && method === "GET") {
    return json(Object.values(USERS).map((u) => ({ key: u.key, display_name: u.display_name, role: u.role })));
  }
  if (url.pathname.startsWith("/auth/demo/") && method === "POST") {
    const key = url.pathname.split("/")[3];
    if (!USERS[key]) {
      return json({ detail: "Unknown demo user" }, 404);
    }
    return json({ token: `mock.${key}`, user: userFor(key) });
  }
  if (url.pathname === "/auth/login" && method === "POST") {
    for (const user of Object.values(USERS)) {
      if (user.username === body.username && body.password === DEMO_PASSWORD) {
        return json({ token: `mock.${user.key}`, user: userFor(user.key) });
      }
    }
    return json({ detail: "Invalid username or password" }, 401);
  }

  // ----- everything else needs a token -----
  const key = keyFromHeaders(init);
  if (key === null) {
    return json({ detail: "Not authenticated" }, 401);
  }
  const user = userFor(key);

  if (url.pathname === "/me") {
    return json(user);
  }
  if (url.pathname === "/ask" && method === "POST") {
    return askResponse(user, String(body.question || ""));
  }
  if (url.pathname === "/traces") {
    const visible = traces.filter((t) => user.is_admin || t.user === user.key);
    const summaries = visible.slice(-50).reverse().map((t) => ({
      trace_id: t.trace_id, user: t.user, question: t.question, time: t.time, total_ms: t.total_ms,
      not_found: t.not_found,
    }));
    return json(summaries);
  }
  if (url.pathname.startsWith("/traces/")) {
    const id = decodeURIComponent(url.pathname.slice("/traces/".length));
    const trace = traces.find((t) => t.trace_id === id && (user.is_admin || t.user === user.key));
    return trace ? json(trace) : json({ detail: "Trace not found" }, 404);
  }
  if (url.pathname === "/dataset/stats") {
    return json(DATASET_STATS);
  }
  if (url.pathname === "/dataset/sample") {
    return json(sampleDocs(user, url.searchParams.get("source") || "slack"));
  }
  if (url.pathname === "/eval") {
    return json(EVAL_RESULTS);
  }
  if (url.pathname.startsWith("/admin/")) {
    if (!user.is_admin) {
      return json({ detail: "Admin only" }, 403);
    }
    if (url.pathname === "/admin/reassign" && method === "POST") {
      if (!(body.account in assignments) || !USERS[body.to_user]) {
        return json({ detail: "Unknown account or user" }, 400);
      }
      assignments[body.account] = body.to_user;
    }
    if (url.pathname === "/admin/reset" && method === "POST") {
      assignments = defaultAssignments();
    }
    const list: AccountOwner[] = Object.entries(assignments).map(([account, owner]) => ({ account, owner }));
    return json(list);
  }
  return json({ detail: "Not found" }, 404);
}

// ---------- /ask: a fake pipeline that streams SSE frames with delays ----------

function frame(event: string, data: unknown): string {
  // Windows line endings on purpose: sse-starlette sends \r\n, so the mock exercises the same parsing
  return `event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;
}

function fakeTop(prefix: string, count: number, start: number, step: number) {
  const top = [];
  for (let i = 0; i < count; i++) {
    top.push({ chunk_id: `${prefix}_${1000 + i * 37}::0${i % 4}`, score: Number((start - i * step).toFixed(3)) });
  }
  return top;
}

function mockFilter(user: User) {
  if (user.key === "contractor") {
    return { $or: [{ access_level: { $eq: "public" } },
      { $and: [{ access_level: { $eq: "internal" } }, { department: { $eq: "engineering" } }] }] };
  }
  const accountRule = user.accounts === "*" ? [] : [{ account: { $in: ["", ...user.accounts] } }];
  return {
    $or: [
      { access_level: { $in: ["public", "internal"] } },
      { $and: [{ access_level: { $eq: "confidential" } }, { department: { $in: user.departments } }, ...accountRule] },
    ],
  };
}

function askResponse(user: User, question: string): Response {
  const example = (EXAMPLE_QUESTIONS[user.key] || []).find((q) => q.question === question);
  const account = ACCOUNTS.find((a) => question.toLowerCase().includes(a.toLowerCase())) || "";
  const hasAccount = account !== "" && (user.accounts === "*" || user.accounts.includes(account));
  const notFound = example?.kind === "not_found" || (account !== "" && !hasAccount);
  const confidential = account !== "" && hasAccount;

  const traceId = `t_mock_${Date.now()}`;
  const bestRerank = notFound ? -4.1 : 3.2;
  const stages: StageEvent[] = [
    { trace_id: traceId, stage: "filter", ms: 1, data: { filter: mockFilter(user), user: user.key } },
    { stage: "dense", ms: 180, data: { count: 30, top: fakeTop("doc", 5, 0.71, 0.02) } },
    { stage: "sparse", ms: 95, data: { count: 30, top: fakeTop("doc", 5, 14.2, 1.1) } },
    { stage: "rrf", ms: 0, data: { count: 30, k: 60, top: fakeTop("doc", 5, 0.032, 0.001) } },
    { stage: "rerank", ms: 410, data: { count: 6, top: fakeTop("doc", 6, bestRerank, 0.8) } },
    { stage: "gate", ms: 0, data: { best: bestRerank, threshold: -2.0, passed: !notFound } },
  ];
  if (!notFound) {
    stages.push({ stage: "llm", ms: 2900, data: { model: "gemini-flash-lite-latest", prompt_chars: 7412 } });
    stages.push({ stage: "checks", ms: 1, data: { dropped_citations: [], policy_violations: 0 } });
  }

  const sources: Source[] = notFound ? [] : confidential ? confidentialSources(account) : internalSources();
  const answer: AnswerEvent = {
    trace_id: traceId,
    answer: notFound
      ? "I don't know based on the documents you can access."
      : confidential
        ? `${account} renewed for two years with a 12% volume discount [1], conditional on moving to a dedicated ` +
          `Redwood Private cluster in Q1 [2].`
        : "Roll back by pinning the previous model version in the deployment manifest [1] and draining the canary " +
          "pool before restarting the runtime pods [2].",
    not_found: notFound,
    warning: confidential
      ? "Contains confidential information: confidential (hubspot, gmail). Do not share outside sales, customer_success."
      : null,
    sources,
    timings: { total_ms: 0 },
  };
  let total = 0;
  for (const s of stages) {
    total += s.ms;
  }
  answer.timings.total_ms = total;

  traces.push({
    trace_id: traceId, user: user.key, question, time: new Date().toISOString(), total_ms: total,
    not_found: notFound, stages, answer,
  });

  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      for (const stage of stages) {
        // scaled-down real timings so the rows visibly tick in one by one
        await sleep(Math.min(250 + stage.ms / 4, 900));
        controller.enqueue(encoder.encode(frame("stage", stage)));
      }
      await sleep(200);
      controller.enqueue(encoder.encode(frame("answer", answer)));
      controller.enqueue(encoder.encode(frame("done", {})));
      controller.close();
    },
  });
  return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

function internalSources(): Source[] {
  return [
    {
      n: 1, chunk_id: "doc_48213::02", doc_id: "doc_48213", title: "Runbook: Model deployment rollback",
      source: "confluence", access_level: "internal", account: "", timestamp: "2026-03-14T09:12:00Z",
      snippet: "Runbook: Model deployment rollback | Steps\n1. Pin the previous model version in deploy/manifest.yaml. " +
        "2. Drain the canary pool (kubectl drain ...). 3. Restart runtime pods one zone at a time and watch p95 latency.",
    },
    {
      n: 2, chunk_id: "doc_90112::00", doc_id: "doc_90112", title: "eng-runtime",
      source: "slack", access_level: "internal", account: "", timestamp: "2026-04-02T16:40:00Z",
      snippet: "eng-runtime | thread\nreminder: drain the canary pool BEFORE restarting pods, otherwise in-flight " +
        "streaming requests get cut and customers see timeouts.",
    },
  ];
}

function confidentialSources(account: string): Source[] {
  return [
    {
      n: 1, chunk_id: "doc_77310::00", doc_id: "doc_77310", title: account, source: "hubspot",
      access_level: "confidential", account, timestamp: "2026-02-20T11:00:00Z",
      snippet: `${account} | deal\nStage: Closed won. Term: 24 months. Discount: 12% on committed volume. ` +
        "Owner: account team. Notes: renewal tied to Redwood Private migration.",
    },
    {
      n: 2, chunk_id: "doc_51877::01", doc_id: "doc_51877", title: `Re: ${account} renewal terms`, source: "gmail",
      access_level: "confidential", account, timestamp: "2026-02-18T15:22:00Z",
      snippet: "Re: renewal terms | body\nWe can agree to the 12% if the move to a dedicated Redwood Private cluster " +
        "happens in Q1, as discussed on the call.",
    },
  ];
}

// ---------- dataset + eval fixtures ----------

const DATASET_STATS: DatasetStats = {
  documents: 5000,
  chunks: 27412,
  by_source: {
    slack: 1712, gmail: 1104, linear: 512, google_drive: 431, hubspot: 388, fireflies: 297, github: 224,
    jira: 180, confluence: 152,
  },
  by_why: { gold: 722, hard_negative: 2311, fill: 1967 },
  by_level: { public: 1180, internal: 15904, confidential: 8790, restricted: 1538 },
  by_department_level: [
    { department: "engineering", access_level: "internal", chunks: 7120 },
    { department: "engineering", access_level: "confidential", chunks: 1340 },
    { department: "support", access_level: "internal", chunks: 3010 },
    { department: "customer_success", access_level: "confidential", chunks: 1890 },
    { department: "sales", access_level: "confidential", chunks: 5560 },
    { department: "marketing", access_level: "public", chunks: 1180 },
    { department: "product", access_level: "internal", chunks: 2470 },
    { department: "finance", access_level: "restricted", chunks: 812 },
    { department: "leadership", access_level: "restricted", chunks: 726 },
    { department: "company", access_level: "internal", chunks: 3304 },
  ],
  questions_by_type: {
    basic: 175, semantic: 125, intra_document_reasoning: 40, project_related: 40, constrained: 30,
    conflicting_info: 20, completeness: 20, miscellaneous: 20, info_not_found: 20, high_level: 10,
  },
  accounts: 412,
};

function sampleDocs(user: User, source: string): SampleDoc[] {
  const docs: SampleDoc[] = [];
  const contractor = user.key === "contractor";
  for (let i = 0; i < 5; i++) {
    const level = contractor ? (i % 2 === 0 ? "public" : "internal") : i === 4 ? "confidential" : "internal";
    const department = contractor ? (level === "public" ? "marketing" : "engineering") : i === 4 ? user.departments[0] : "engineering";
    docs.push({
      doc_id: `doc_${source}_${2000 + i}`,
      title: `${source} sample document ${i + 1}`,
      source,
      department,
      access_level: level,
      account: "",
      timestamp: `2026-0${(i % 9) + 1}-1${i}T10:00:00Z`,
      preview: `Mock preview text for a ${level} ${department} document from ${source}. The real backend returns ` +
        "the first 800 characters of the document here, filtered by the signed-in user's permissions.",
    });
  }
  return docs;
}

const EVAL_RESULTS: EvalResults = {
  run_at: "2026-11-04T18:30:00Z",
  questions: 500,
  retrieval: {
    overall: { "hit@1": 0.21, "hit@5": 0.38, "hit@10": 0.46, "recall@10": 0.4, mrr: 0.28 },
    by_type: {
      basic: { "hit@1": 0.29, "hit@5": 0.5, "hit@10": 0.58, "recall@10": 0.55, mrr: 0.38 },
      semantic: { "hit@1": 0.18, "hit@5": 0.34, "hit@10": 0.43, "recall@10": 0.4, mrr: 0.25 },
      conflicting_info: { "hit@1": 0.15, "hit@5": 0.3, "hit@10": 0.4, "recall@10": 0.27, mrr: 0.21 },
      completeness: { "hit@1": 0.1, "hit@5": 0.25, "hit@10": 0.35, "recall@10": 0.2, mrr: 0.16 },
    },
    before_rerank: { "hit@1": 0.14, "hit@5": 0.31, "hit@10": 0.42, "recall@10": 0.36, mrr: 0.21 },
  },
  permissions: {
    total_leaks: 0,
    matrix: [
      { user: "engineer", questions: 500, leaks: 0, answered: 301, refused: 199, matches_expected: 452 },
      { user: "support", questions: 500, leaks: 0, answered: 322, refused: 178, matches_expected: 447 },
      { user: "ae", questions: 500, leaks: 0, answered: 356, refused: 144, matches_expected: 455 },
      { user: "vp", questions: 500, leaks: 0, answered: 431, refused: 69, matches_expected: 463 },
      { user: "contractor", questions: 500, leaks: 0, answered: 188, refused: 312, matches_expected: 441 },
    ],
  },
  answers: {
    sample: 60,
    fact_coverage: 0.71,
    valid_citations: 1.0,
    refusal_on_not_found: 0.9,
    by_type: {
      basic: { fact_coverage: 0.8, valid_citations: 1.0 },
      semantic: { fact_coverage: 0.69, valid_citations: 1.0 },
      info_not_found: { refusal: 0.9 },
    },
  },
  latency_ms: {
    p50: { filter: 1, dense: 180, sparse: 95, rrf: 0, rerank: 410, llm: 2900, total: 3700 },
    p95: { filter: 2, dense: 420, sparse: 210, rrf: 1, rerank: 780, llm: 5800, total: 7100 },
  },
  no_answer_threshold: -2.0,
};
