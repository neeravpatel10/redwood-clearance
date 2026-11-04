# Discovery brief: Redwood Clearance

> The one-page discovery brief written before any code. The customer is fictional;
> the data is the synthetic EnterpriseRAG-Bench corpus (MIT).

## Customer
**Redwood Inference**, an AI-inference-as-a-service company (about 530 employees, about 120 enterprise customers),
selling a hosted API, dedicated capacity and private (VPC) deployments.

## Users
| User | Daily question |
|---|---|
| Account executive | "What did we promise Northbridge Bank about rollback guarantees?" |
| Support agent | "Has this streaming-timeout bug been seen before, and what was the fix?" |
| Engineer | "Why did we change the KV-cache prefetch default last quarter?" |
| Sales VP | "Which customers are blocked on the private-deployment upgrade?" |
| Contractor | "How do I run the perf-canary rollback runbook?" |

## Current workflow (what is broken)
The answer to one question is spread across Slack channels, email threads, call transcripts (Fireflies), support
tickets (Jira), CRM notes (HubSpot), wiki pages (Confluence), Drive docs, GitHub PRs and Linear issues: 9 systems,
about 512,000 documents. People search each system by hand or ask in Slack. Answers are slow, incomplete, and
sometimes wrong because a newer document contradicts an older one.

## Constraints
- **Permissions are not optional.** Customer emails, CRM deals and customer calls are confidential to the owning
  account team; finance and HR content is restricted; contractors see only engineering and public material.
  A chatbot that ignores this cannot be deployed.
- **Conflicting and stale sources** exist on purpose (near-duplicates with updated facts).
- **Some questions have no answer** in the data; the system must say so instead of guessing.
- Runs on one laptop for the demo: local embeddings (Ollama, nomic-embed-text), Pinecone free plan, Gemini API.

## Success metric
- **0 permission leaks**: no chunk a user may not see is ever sent to the model, across 5 users x 500 questions.
- Retrieval: the gold document in the top 10 for most answerable questions, reported per question type.
- Answers: grounded and cited; "I don't know" on info-not-found questions.
- Time to answer under about 10 seconds on the demo laptop.
