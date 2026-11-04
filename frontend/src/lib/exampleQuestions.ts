// The 4 example question chips on /chat, per persona key. Edit the texts here (one place).
//
// Each persona gets one of each kind:
//   answerable  - this user can see the gold documents
//   conflicting - documents disagree (conflicting_info question type)
//   not_found   - the data does not contain the answer (info_not_found); the app must say "I don't know"
//   account     - names a customer account; only the account team (ae, vp) may see its confidential documents
//
// Real questions from data/processed/golden.jsonl (ids in the comments), each checked through the real pipeline
// (2026-11-04): the answerable and conflicting chips answered for their persona (the account chip for ae and vp)
// and matched the gold answer; the not_found chips (qst_0485 as engineer, qst_0484 as vp) and the account chip for
// engineer, support and contractor gave the refusal.
// The account chip is the same for everyone (qst_0015, Satellite Grove, one of the ae's accounts), so each persona
// sees what the permission rule does with it.

export type ExampleKind = "answerable" | "conflicting" | "not_found" | "account";
export type ExampleQuestion = { kind: ExampleKind; question: string };

// qst_0015, Satellite Grove (hubspot, sales, confidential)
const ACCOUNT_QUESTION =
  "What was the high-percentile latency concern reported after a smoke test of about 50 concurrent streaming chat sessions for Satellite Grove?";
// qst_0485 (info_not_found)
const NOT_FOUND_QUESTION =
  "In the CSRL \"delayed_with_handover\" admission response, what is the exact queue token format (encoding + required fields) and what signing/validation mechanism is used to prevent cross-tenant or cross-region replay?";

export const EXAMPLE_QUESTIONS: Record<string, ExampleQuestion[]> = {
  engineer: [
    // qst_0011
    { kind: "answerable", question: "How long is the validity period for the telemetry driven runbook author certification from the operator training bootcamp?" },
    // qst_0421
    { kind: "conflicting", question: "Default TTL for the cross-account GPU warm-pool handoff handshake token?" },
    { kind: "not_found", question: NOT_FOUND_QUESTION },
    { kind: "account", question: ACCOUNT_QUESTION },
  ],
  support: [
    // qst_0025
    { kind: "answerable", question: "In the enterprise tenant cutover go-live runbook, what latency threshold triggers escalation based on the 95th percentile being too high, and how long does it need to be sustained?" },
    // qst_0414
    { kind: "conflicting", question: "INC-9821: was the degraded GPU node an OOM or intermittent driver/kernel launch stalls?" },
    { kind: "not_found", question: NOT_FOUND_QUESTION },
    { kind: "account", question: ACCOUNT_QUESTION },
  ],
  ae: [
    // qst_0035
    { kind: "answerable", question: "For regulated customer private VPC deployments, what is the tenant-facing monthly availability target for the inference endpoint?" },
    // qst_0428
    { kind: "conflicting", question: "What monthly token volume discount breakpoints apply for Hosted pricing in the enterprise playbook?" },
    { kind: "not_found", question: NOT_FOUND_QUESTION },
    { kind: "account", question: ACCOUNT_QUESTION },
  ],
  vp: [
    // qst_0130
    { kind: "answerable", question: "What latency goals did the founder of Birch Branch Apps mention for short in-app chat responses during their early discovery call?" },
    // qst_0428
    { kind: "conflicting", question: "What monthly token volume discount breakpoints apply for Hosted pricing in the enterprise playbook?" },
    // qst_0484
    { kind: "not_found", question: "What is the complete mapping of `billing_tag` → Finance GL code (and cost center owner) used for chargebacks in the Eval Budget Ledger, and where is that mapping source-of-truth maintained?" },
    { kind: "account", question: ACCOUNT_QUESTION },
  ],
  contractor: [
    // qst_0023
    { kind: "answerable", question: "In the customer docs plan for the opt-in quantization profile feature, what are the review roles required before the documentation can be merged?" },
    // qst_0424
    { kind: "conflicting", question: "For the Interactive Latency Canvas, what are the current prompt_len_bucket cutoffs (short/medium/long)?" },
    { kind: "not_found", question: NOT_FOUND_QUESTION },
    { kind: "account", question: ACCOUNT_QUESTION },
  ],
};

export const KIND_LABEL: Record<ExampleKind, string> = {
  answerable: "Answerable",
  conflicting: "Conflicting info",
  not_found: "Not in the data",
  account: "Account-scoped",
};
