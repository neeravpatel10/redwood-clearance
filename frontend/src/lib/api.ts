// Typed client for every backend endpoint in docs/05_api_spec.md, plus the token store.
//
// - Base URL: NEXT_PUBLIC_API_URL (default http://localhost:8000).
// - Token: kept in memory and in sessionStorage (never localStorage, never the password). Sign out clears both.
// - A 401 on a signed-in call clears the token and sends the browser to /login.
// - NEXT_PUBLIC_MOCK=1 swaps the network for src/lib/mock.ts (fixture data, same shapes) so the UI runs with no backend.
//
// EXAMPLE: const { token, user } = await api.login("jane.doe", "redwood-demo")  ->  user.role === "Engineer"

export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const MOCK = process.env.NEXT_PUBLIC_MOCK === "1";

// ---------- shapes (exactly as in 05_api_spec.md) ----------

export type User = {
  username: string;
  display_name: string;
  role: string;
  departments: string[];
  clearance: string;
  accounts: string[] | "*";
  is_admin: boolean;
  key: string;
};

export type LoginResponse = { token: string; user: User };
export type DemoPersona = { key: string; display_name: string; role: string };
export type Health = { status: string; index: string; chunks: number };

export type AccessLevel = "public" | "internal" | "confidential" | "restricted";

/** One `event: stage` frame. trace_id is only on the first one. */
export type StageEvent = {
  trace_id?: string;
  stage: string;
  ms: number;
  data: Record<string, unknown>;
};

export type Source = {
  n: number;
  chunk_id: string;
  doc_id: string;
  title: string;
  source: string;
  access_level: AccessLevel;
  account: string;
  timestamp: string;
  snippet: string;
};

/** The `event: answer` frame. */
export type AnswerEvent = {
  trace_id: string;
  answer: string;
  not_found: boolean;
  warning: string | null;
  sources: Source[];
  timings: { total_ms: number };
};

export type TraceSummary = {
  trace_id: string;
  user: string;
  question: string;
  time: string;
  total_ms: number;
  not_found: boolean;
};

/** GET /traces/{id}. The spec says "all stages + answer"; this is the shape the frontend assumes. */
export type TraceDetail = TraceSummary & {
  stages: StageEvent[];
  answer: AnswerEvent | null;
};

export type DatasetStats = {
  documents: number;
  chunks: number;
  by_source: Record<string, number>;
  by_why: Record<string, number>;
  by_level: Record<string, number>;
  by_department_level: { department: string; access_level: AccessLevel; chunks: number }[];
  questions_by_type: Record<string, number>;
  accounts: number;
};

export type SampleDoc = {
  doc_id: string;
  title: string;
  source: string;
  department: string;
  access_level: AccessLevel;
  account: string;
  timestamp: string;
  preview: string;
};

/** hit@1, hit@5, hit@10, recall@10, mrr */
export type RetrievalMetrics = Record<string, number>;

export type LeakRow = {
  user: string;
  questions: number;
  leaks: number;
  answered: number;
  refused: number;
  matches_expected: number;
};

export type EvalResults = {
  run_at: string;
  status?: string; // set only when a run did not finish, e.g. "PARTIAL: ..."
  questions: number;
  retrieval: {
    overall: RetrievalMetrics;
    by_type: Record<string, RetrievalMetrics>;
    before_rerank: RetrievalMetrics;
  };
  permissions: { total_leaks: number; matrix: LeakRow[] };
  answers: {
    sample: number;
    completed?: number;
    models_used?: Record<string, number>; // which model answered how many questions
    judge?: string;
    fact_coverage: number | null;
    valid_citations: number | null;
    refusal_on_not_found: number | null;
    by_type: Record<string, Record<string, number>>;
  };
  latency_ms: { p50: Record<string, number>; p95: Record<string, number> };
  no_answer_threshold: number;
};

export type AccountOwner = { account: string; owner: string };

// ---------- token store ----------

const TOKEN_KEY = "redwood_token";
let memoryToken: string | null = null;

export function getToken(): string | null {
  if (memoryToken === null && typeof window !== "undefined") {
    memoryToken = window.sessionStorage.getItem(TOKEN_KEY);
  }
  return memoryToken;
}

export function setToken(token: string): void {
  memoryToken = token;
  window.sessionStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  memoryToken = null;
  window.sessionStorage.removeItem(TOKEN_KEY);
}

// ---------- requests ----------

/** An HTTP error with the backend's {"detail": "..."} message. status 0 = network error. */
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/**
 * Send one request and return the raw Response (used directly by the /ask stream).
 * Adds the Bearer token, handles network errors, 401 and every other non-2xx status.
 */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getToken();
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const request = { ...init, headers };

  let response: Response;
  try {
    if (MOCK) {
      // loaded only in mock mode, so the fixtures never ship to a real build's first page load
      const { mockFetch } = await import("./mock");
      response = await mockFetch(path, request);
    } else {
      response = await fetch(API_URL + path, request);
    }
  } catch {
    throw new ApiError(0, `Network error: cannot reach the API at ${API_URL}. Is the backend running?`);
  }

  if (response.ok) {
    return response;
  }

  let detail = `HTTP ${response.status}`;
  try {
    const body = await response.json();
    if (body && typeof body.detail === "string") {
      detail = body.detail;
    }
  } catch {
    // body was not JSON; keep the status text
  }

  // ⚠️ a 401 from /auth/login means "wrong password" and must show on the form, not redirect
  if (response.status === 401 && !path.startsWith("/auth/")) {
    clearToken();
    // a full page load (not router.push) on purpose: it drops every bit of the expired user's state
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.href = "/login";
  }
  throw new ApiError(response.status, detail);
}

async function getJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await apiFetch(path, init);
  return (await response.json()) as T;
}

function postJson<T>(path: string, body?: unknown): Promise<T> {
  return getJson<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
}

/** One function per endpoint. */
export const api = {
  health: () => getJson<Health>("/health"),
  login: (username: string, password: string) => postJson<LoginResponse>("/auth/login", { username, password }),
  demoLogin: (key: string) => postJson<LoginResponse>(`/auth/demo/${encodeURIComponent(key)}`),
  demoPersonas: () => getJson<DemoPersona[]>("/auth/demo"),
  me: () => getJson<User>("/me"),
  traces: () => getJson<TraceSummary[]>("/traces"),
  trace: (traceId: string) => getJson<TraceDetail>(`/traces/${encodeURIComponent(traceId)}`),
  datasetStats: () => getJson<DatasetStats>("/dataset/stats"),
  datasetSample: (source: string) => getJson<SampleDoc[]>(`/dataset/sample?source=${encodeURIComponent(source)}`),
  evalResults: () => getJson<EvalResults>("/eval"),
  adminAccounts: () => getJson<AccountOwner[]>("/admin/accounts"),
  adminReassign: (account: string, toUser: string) =>
    postJson<AccountOwner[]>("/admin/reassign", { account, to_user: toUser }),
  adminReset: () => postJson<AccountOwner[]>("/admin/reset"),
};

/** Error message for the UI from anything a call can throw. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403) {
      return `Not allowed (403): ${error.message}`;
    }
    return error.message;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return String(error);
}
