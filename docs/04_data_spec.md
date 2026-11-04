# Data spec

## 1. Source dataset
EnterpriseRAG-Bench (Onyx + UC Berkeley, arXiv 2605.05253, May 2026), Hugging Face
`onyx-dot-app/EnterpriseRAG-Bench`, **MIT license**. Synthetic internal data of "Redwood Inference" (AI inference as a
service). Measured on 2026-11-04:

| Source | Docs | Mean chars | Title means |
|---|---|---|---|
| slack | 285,605 | 3,348 | channel name (`eng-infra`, `sales`, ...) |
| gmail | 121,390 | 7,102 | subject; content starts with From/To/Cc/Date/Subject headers |
| linear | 35,308 | 5,181 | issue title |
| google_drive | 25,108 | 7,053 | file name |
| hubspot | 15,017 | 3,139 | **customer account name** (one record per account) |
| fireflies | 10,173 | 11,493 | meeting title (often "Customer - topic" or "POC weekly sync") |
| github | 8,052 | 4,723 | PR title |
| jira | 6,120 | 5,533 | ticket title (support tickets; body names the customer) |
| confluence | 5,189 | 9,783 | page title (`Runbook: ...`, `Support Process: ...`) |

Columns: `doc_id, source_type, title, content` only. **No permission labels**: we derive them (section 4).

Questions (500): `question_id, question_type, source_types, question, expected_doc_ids, gold_answer, answer_facts`.
Types: basic 175, semantic 125, intra_document_reasoning 40, project_related 40, constrained 30, conflicting_info 20,
completeness 20, miscellaneous 20, info_not_found 20, high_level 10. 722 unique gold documents. 16 questions name a
customer account (e.g. qst_0015 Satellite Grove, qst_0130 Birch Branch Apps, qst_0341 Proxima Bank,
qst_0356 Acme AI, qst_0363 / qst_0376 Northbridge Bank).

Slack channel sizes (full corpus): incidents 24k, eng-platform 23k, eng-runtime 22k, eng-ml 17k, support 16k,
product 16k, eng-releases 15k, customer-success 14k, eng-infra 12k, eng-security 12k, sales 12k, devex 12k,
marketing 10k, docs 9k, eng-oncall 8.5k, partnerships 8k, people-ops 7k, architecture 5.6k, finance 5k, random 4k,
design 3.7k, new-hires 3.4k, eng-sre 3.4k, all-hands 3.3k, eng 1.6k, announcements 1.5k, vendors 1k, lunch-plans,
postmortems, general, help, release-war-room, sports, memes; plus about 200 numeric titles (direct messages).

Internal email domains: `redwoodinference.com`, `redwood.ai`, `redwood.com`, `redwood.example`. Any other domain
in a gmail header = an external (customer or partner) address.

## 2. The slice (`pipeline/01_slice.py`)
- All 500 questions; all 722 gold documents.
- **BM25 hard negatives**: for each question, the top 6 non-gold documents by Okapi BM25 (k1 = 1.2, b = 0.75) over
  `title + "\n" + content[:2000]` of **every** document in the full corpus. Implementation: scikit-learn
  `CountVectorizer` (lowercase, English stop words, `min_df=2`) gives term counts; the BM25 weight of each
  (doc, term) is computed in the script with the written-out formula; question scores = sum of the weights of the
  question's terms. No TF-IDF.
  `idf(t) = ln(1 + (N - df + 0.5) / (df + 0.5))`,
  `w(d, t) = idf(t) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(d) / avg_len))`.
- Random fill: seed 42, documents of at least 300 characters, until 5,000 documents.
- Output `data/slice/docs.parquet` (+ `why`), `data/slice/questions.parquet`.

## 3. Departments and access levels
Departments: `engineering, support, customer_success, sales, product, marketing, finance, people, leadership, company`.

| Level | Meaning |
|---|---|
| public | could be shown to anyone, including contractors (customer-facing docs, `#docs`) |
| internal | any employee |
| confidential | the owning department only; customer data also scoped to the account team |
| restricted | finance, HR (people), leadership only, with restricted clearance |

## 4. Labelling rules (`pipeline/02_label.py`), applied in order, first match wins

**Accounts.** The account list = all HubSpot titles in the **full** corpus (about 15,000 names), minus names shorter
than 6 characters. `find_account(text)`: the first account name found in the first 1,500 characters (longest name
wins when several overlap); "" if none.

**slack** (by channel = title):
| Channels | department | level |
|---|---|---|
| eng-*, eng, incidents, devex, architecture, postmortems, release-war-room | engineering | internal |
| eng-security | engineering | confidential |
| support | support | internal |
| customer-success | customer_success | confidential |
| sales, partnerships | sales | confidential |
| product, design | product | internal |
| marketing | marketing | internal |
| finance, vendors | finance | restricted |
| people-ops | people | restricted |
| docs | company | public |
| all-hands, announcements, general, random, new-hires, help, lunch-plans, sports, memes | company | internal |
| numeric or empty title (direct messages) | people | restricted |

Account for confidential Slack: `find_account(content)`.

**gmail**: parse the header lines. If any address has a non-internal domain: customer email, department `sales`,
level `confidential`, account = `find_account(subject + body)`, else the external domain's first label in title case.
If all addresses are internal: if the subject or first 1,500 characters contain any of
`compensation, salary, offer letter, headcount, layoff, termination, board, budget, payroll, equity` -> leadership,
restricted; else company, internal.

**hubspot**: sales, confidential, account = title.

**fireflies**: if the title or the `summary:` paragraph names an account (`find_account`) or contains
`discovery, POC, pilot, renewal, QBR, kickoff` together with an external company name: customer_success,
confidential, account = that account; otherwise company, internal.

**jira**: support, internal, account = `find_account(content)` (informational, not used for access).

**confluence / google_drive** (by title, case-insensitive):
| Title contains | department | level |
|---|---|---|
| comp, salary, headcount, layoff, board, budget, payroll | leadership | restricted |
| renewal, pricing, deal, pipeline, quota, discount, contract | sales | confidential |
| customer communications, faq, getting started, quickstart, public, release notes, changelog | company | public |
| runbook, architecture, design, spec, rfc, kernel, routing, latency, gpu, infra | engineering | internal |
| support process, escalation, ticket | support | internal |
| onboarding playbook, customer success, game day, go-live | customer_success | internal |
| anything else | company | internal |

**github, linear**: engineering, internal.

**timestamp**: the first date found in the first 600 characters (`YYYY-MM-DD`, or `Mon, Jun 3, 2025`-style in gmail
`Date:`), normalised to ISO `YYYY-MM-DD`; "" if none.

The label report must show the distribution; if a target in FR-03 is missed, tune the keyword lists and record the
change at the top of `02_label.py` and in the report.

## 5. Chunking (`pipeline/03_chunk.py`)
Header line on every chunk: `<title> | <part>` (part = section name, message range, or `part n`).
| Source | Split |
|---|---|
| gmail | at each `From:` header line (one email per chunk); long emails split by paragraphs |
| slack | groups of consecutive lines up to about 1,200 characters (never split a message) |
| fireflies | the `summary:` block as one chunk, then the transcript in about 1,200-character windows |
| confluence | at `h1.` / `h2.` headings |
| everything else | paragraphs packed up to about 1,200 characters |
Any piece over 1,800 characters is split again at paragraph or sentence boundaries; pieces under 80 characters are
merged into the neighbour. Each chunk inherits the document's labels.

## 6. Pinecone index `redwood`
Serverless (aws us-east-1), namespace `chunks`, built with `SchemaBuilder`:
```
embedding     dense_vector  768  cosine
sparse        sparse_vector
text          string  full_text_search {"language": "en"}   (stored, returned with results)
access_level  string  filterable
department    string  filterable
account       string  filterable
source        string  filterable
doc_id        string  filterable
title         string
timestamp     string
```
Record: `{"_id": chunk_id, "text", "access_level", "department", "account", "source", "doc_id", "title",
"timestamp", "embedding": [768 floats], "sparse": {"indices": [...], "values": [...]}}`.

Pinecone's free plan allows a few indexes per project and a monthly read (egress) limit: this project uses one
index, `redwood`, and reads only ids, scores and labels from it (the text comes from `chunks.parquet`).

## 7. Personas (`backend/app/users.json`)
| key | departments | clearance | accounts | admin |
|---|---|---|---|---|
| engineer | engineering | confidential | [] | no |
| support | support, customer_success | confidential | [] (see note) | no |
| ae | sales, customer_success | confidential | 5 accounts chosen in 05_golden.py: accounts named by the account questions whose gold docs are account-scoped confidential (fallback: the 5 accounts with the most confidential chunks) | no |
| vp | sales, customer_success, leadership, finance | restricted | "*" | yes |
| contractor | engineering | internal | [] | no |

Note on `support`: under FR-21, account-scoped confidential customer_success chunks are visible to support only when
the chunk has no account; customer-specific ones need the account. This is intended: support works from Jira
(internal), not from account-team notes.

Display names: real names from the dataset's internal email headers (`@redwoodinference.com` and friends), one per
persona with a matching job (an engineer's name from engineering mail, etc.). Usernames: `firstname.lastname`.
Demo password for all five: from `DEMO_PASSWORD` in `.env` (default documented in `.env.example`: `redwood-demo`).

## Deviations (recorded by the developer, M1, 2026-11-04)
1. **Pinecone schema (section 6).** The SDK / server reject metadata-only field declarations on create
   (`string filterable`, plain `string`). The index schema therefore declares only the searched fields:
   `embedding` (dense 768 cosine), `sparse` (sparse_vector), `text` (string, full_text_search en). `access_level`,
   `department`, `account`, `source`, `doc_id`, `title`, `timestamp` are upserted with every record and Pinecone
   indexes them for filtering automatically. The filter shape of `policy.pinecone_filter` (`$or` / `$and` / `$eq` /
   `$in`, including `$in` with `""` for "no account") was verified live on the `redwood` index before indexing
   (dense and sparse searches returned exactly the `allowed` set for 4 users x 9 label combinations); no
   redesign was needed.
2. **Slice hard negatives (section 2).** "Top 6 non-gold documents per question" is applied literally: the union of
   each question's top 6, so questions on the same topic share some (2,921 hard negatives, not 3,000). Ties are broken
   by corpus order (stable sort) so the slice is deterministic. 4 doc_ids appear twice in the raw corpus; repeats are
   dropped before the random fill.
3. **Labelling (section 4).**
   - Keywords match whole words (plural allowed), case-insensitive. Substring matching made "comp" hit "compliance",
     "board" hit "onboarding", "spec" hit "inspection".
   - Public was 1.3% with the spec's lists (target 3%). The confluence / google_drive public list gained:
     customer communication, customer-facing, customer brief, customer impact brief, case study, one-pager, known
     issue, workaround, status page, sdk, positioning, guide, integration, launch, overview (public now 3.0%).
   - "budget" was removed from the confluence / google_drive restricted list: 13 of its 14 hits were SRE
     "error budget" / "token budget" engineering pages (restricted now 3.4%).
   - Gmail: 657 of 730 slice emails are stored as a Python list of strings with escaped line breaks; `02_label.py`
     unpacks them into plain text (stored in `docs_labeled.parquet`, used by the chunker). Any domain containing
     "redwood" is internal (the data also uses redwood.inference, redwood-inference.com, redwoodai.com, sub-domains).
   - Slack titles that are export paths (`slack/<channel>/...json`) use the channel in the path; titles that are
     neither a channel nor a number (thread summaries) are company / internal (the spec had no default).
   - Fireflies "external company name": a title part made only of capitalised words (1-4), not Redwood, not only
     generic meeting words.
   - "Known account" (FR-03): a HubSpot name, or for gmail / fireflies the spec's own fallback (domain label,
     meeting-title company); the report lists those (569 names).
4. **Labels file.** `02_label.py` writes `data/slice/docs_labeled.parquet` (the slice + labels) instead of changing
   `docs.parquet` in place, so 01 and 02 can be re-run independently.
5. **Personas (section 7).** users.json also has `key` (engineer, support, ae, vp, contractor: the demo-link key)
   and `title` (job title from the person's e-mail signature). `role` values: engineer, support, account_executive,
   sales_vp, contractor; `policy.is_contractor` checks `role == "contractor"`. The contractor (Evan Brooks) appears
   in an internal e-mail header and is described in the data as "contractor on Search relevancy".
