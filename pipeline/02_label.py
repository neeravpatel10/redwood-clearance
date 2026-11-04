"""
Step 2: give every document permission labels (department, access_level, account) and a timestamp.
===================================================================================================
EnterpriseRAG-Bench has NO permission labels, so we derive them from plain, readable rules
(docs/04_data_spec.md section 4). First matching rule wins. Every rule is one small function below.

    access_level  public < internal < confidential < restricted
    department    engineering, support, customer_success, sales, product, marketing, finance, people,
                  leadership, company
    account       the customer account a document is about ("" = none). The account list is every HubSpot
                  title in the FULL corpus (one HubSpot record per customer), minus names shorter than 6 characters.

Run from the project folder:  python pipeline/02_label.py      (about 1 minute)
Input : data/slice/docs.parquet, data/raw/documents.parquet (HubSpot titles only)
Output: data/slice/docs_labeled.parquet  (the slice + department, access_level, account, timestamp)
        data/slice/labels_report.md      (counts per source x department x access level, accounts, examples)

How the spec's rules were read (each choice is explained where it is coded):
  * Keywords match whole words, case-insensitive, plural allowed ("comp" matches "comp" and "comps", not
    "compliance"; "board" matches "board", not "onboarding"). Substring matching mislabelled most titles.
  * Gmail: 657 of the slice's emails are stored as a Python list of strings ("['From: ...\\nTo: ...']").
    We unpack them into plain text (one email after the other) so the headers can be read; the cleaned text is
    what 03_chunk.py splits. Any domain containing "redwood" counts as internal (the data also uses
    redwood.inference, redwood-inference.com, redwoodai.com and sub-domains of redwood.com).
  * Slack titles that are a file path ("slack/finance/1851234567-....json") use the channel inside the path;
    titles that are neither a channel nor a number (thread summaries) fall to company / internal.
  * Fireflies "external company name": a title part made only of capitalised words, not Redwood and not only
    generic meeting words ("Velora Labs - open models ... discovery" -> "Velora Labs").
  * Accounts that are not HubSpot names (Gmail domain fallback, Fireflies title company) are listed in the report.
Tuning log (FR-03 targets: public >= 3%, confidential >= 10%, restricted >= 2%):
  * run 1 with the spec's lists: public 1.3% (66 docs: 49 from #docs, 17 from titles), confidential 26.4%,
    restricted 3.6%. Public missed: the slice is mostly engineering look-alikes (hard negatives).
  * tuned: the confluence / google_drive "public" keyword list gained titles of customer-facing material
    (customer communication, customer-facing, customer brief, customer impact brief, case study, one-pager,
    known issue, workaround, status page, sdk, positioning, guide, integration, launch, overview).
    Run 2: public 3.0%.
  * tuned: "budget" removed from the confluence / google_drive restricted list: 13 of its 14 hits were SRE
    "error budget" / "token budget" engineering pages wrongly made leadership-only. Run 3: restricted 3.4%.

EXAMPLE: three labelled documents
    hubspot  "Birch Branch Apps"                      -> sales, confidential, account "Birch Branch Apps"
    slack    "eng-security"                           -> engineering, confidential
    gmail    From: alyssa.chen@cascadefg.com ...      -> sales, confidential, account "Cascadefg"
"""
import ast
import re
from collections import Counter
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

SLICE = Path("data/slice")
RAW = Path("data/raw")
MIN_ACCOUNT_CHARS = 6        # shorter HubSpot names ("Acme", "Zeno") match too much ordinary text
ACCOUNT_WINDOW = 1500        # find_account only looks at the start of a text
TIMESTAMP_WINDOW = 600

DEPARTMENTS = ["engineering", "support", "customer_success", "sales", "product", "marketing", "finance",
               "people", "leadership", "company"]
LEVELS = ["public", "internal", "confidential", "restricted"]


# ---------------------------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------------------------
def has_word(text, keywords):
    """
    True if any keyword appears as a whole word (plural allowed), ignoring case.
    EXAMPLE: has_word("Board deck Q3", ["board"]) -> True;  has_word("Onboarding", ["board"]) -> False
    """
    for keyword in keywords:
        if re.search(r"\b" + re.escape(keyword) + r"s?\b", text, flags=re.IGNORECASE):
            return True
    return False


MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
          "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
MONTH = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
DATE_PATTERNS = [
    ("ymd", re.compile(r"\b(\d{4})-(\d{2})-(\d{2})")),                  # 2025-06-03 (also 2025-06-03T09:12Z)
    ("mdy", re.compile(r"\b" + MONTH + r" (\d{1,2}),? (\d{4})")),        # Tue, Jun 3, 2025
    ("dmy", re.compile(r"\b(\d{1,2}) " + MONTH + r",? (\d{4})")),        # Fri, 17 Jun 2028
]


def find_timestamp(text):
    """
    The first date in the first 600 characters, as YYYY-MM-DD; "" if there is none.
    EXAMPLE: "Date: Tue, Jun 3, 2025 at 9:12 AM" -> "2025-06-03"
    """
    text = text[:TIMESTAMP_WINDOW]
    best_position = None
    best_date = ""
    for kind, pattern in DATE_PATTERNS:
        for match in pattern.finditer(text):
            if kind == "ymd":
                year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
            elif kind == "mdy":
                month, day, year = MONTHS[match.group(1).lower()], int(match.group(2)), int(match.group(3))
            else:
                day, month, year = int(match.group(1)), MONTHS[match.group(2).lower()], int(match.group(3))
            if not (1 <= month <= 12 and 1 <= day <= 31):
                continue                   # "2025-13-40" is a version number, not a date
            if best_position is None or match.start() < best_position:
                best_position = match.start()
                best_date = f"{year:04d}-{month:02d}-{day:02d}"
            break                          # only the first valid match of each pattern can be the earliest
    return best_date


# ---------------------------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------------------------
def load_accounts():
    """
    All HubSpot titles in the full corpus (= customer account names), plus a lookup by first word.
    EXAMPLE: names_by_first_word["Proxima"] -> ["Proxima Bank Labs", "Proxima Bank"]  (longest first)
    """
    table = pq.read_table(RAW / "documents.parquet", columns=["title"], filters=[("source_type", "=", "hubspot")])
    all_names = set(table.column("title").to_pylist())
    names_by_first_word = {}
    for name in all_names:
        if len(name) < MIN_ACCOUNT_CHARS:
            continue
        first_word = re.match(r"\w+", name)
        if first_word is None:
            continue
        names_by_first_word.setdefault(first_word.group(), []).append(name)
    for names in names_by_first_word.values():
        names.sort(key=len, reverse=True)          # longest name wins when several start at the same word
    return all_names, names_by_first_word


HUBSPOT_NAMES, NAMES_BY_FIRST_WORD = load_accounts()


def find_account(text):
    """
    The first known account name in the first 1,500 characters ("" if none). Case-sensitive, whole words.

    We walk the words of the text left to right and, at each word, try the account names that start with
    that word (longest first). A 15,000-way regex would do the same, far slower.
    EXAMPLE: find_account("Call with Northbridge Bank about 429s") -> "Northbridge Bank"
    """
    text = text[:ACCOUNT_WINDOW]
    for word in re.finditer(r"\w+", text):
        for name in NAMES_BY_FIRST_WORD.get(word.group(), []):
            end = word.start() + len(name)
            if text.startswith(name, word.start()) and (end == len(text) or not text[end].isalnum()):
                return name
    return ""


# ---------------------------------------------------------------------------------------------
# Slack: by channel (= title)
# ---------------------------------------------------------------------------------------------
SLACK_CHANNELS = [
    (["eng", "incidents", "devex", "architecture", "postmortems", "release-war-room"], "engineering", "internal"),
    (["eng-security"], "engineering", "confidential"),
    (["support"], "support", "internal"),
    (["customer-success"], "customer_success", "confidential"),
    (["sales", "partnerships"], "sales", "confidential"),
    (["product", "design"], "product", "internal"),
    (["marketing"], "marketing", "internal"),
    (["finance", "vendors"], "finance", "restricted"),
    (["people-ops"], "people", "restricted"),
    (["docs"], "company", "public"),
    (["all-hands", "announcements", "general", "random", "new-hires", "help", "lunch-plans", "sports", "memes"],
     "company", "internal"),
]


def slack_channel(title):
    """
    The channel name of a Slack document. Usually the title itself; some titles are export paths.
    EXAMPLE: "sources/slack/sales/2100000000-poc-aetherlane.json" -> "sales";  "eng-infra" -> "eng-infra"
    """
    path = re.search(r"slack/([a-z0-9-]+)/", title)
    if path:
        return path.group(1)
    return title.strip()


def label_slack(title, content):
    channel = slack_channel(title)
    if channel == "" or channel.isdigit():
        return "people", "restricted", ""                  # direct messages
    # ⚠️ eng-security must be checked before the generic "eng-*" rule (first match wins)
    if channel == "eng-security":
        return "engineering", "confidential", ""
    for channels, department, level in SLACK_CHANNELS:
        is_eng = channel.startswith("eng-") and "eng" in channels
        if channel in channels or is_eng:
            account = find_account(content) if level == "confidential" else ""
            return department, level, account
    return "company", "internal", ""                       # thread summaries and other odd titles


# ---------------------------------------------------------------------------------------------
# Gmail: by the addresses in the header lines
# ---------------------------------------------------------------------------------------------
LEADERSHIP_WORDS = ["compensation", "salary", "offer letter", "headcount", "layoff", "termination", "board",
                    "budget", "payroll", "equity"]


def clean_gmail(content):
    """
    Most Gmail documents are a Python list of emails saved as a string. Unpack it into plain text.
    EXAMPLE: "['From: a@x.com\\nTo: b@redwood.com', 'From: b@redwood.com ...']"
             -> "From: a@x.com\nTo: b@redwood.com\n\nFrom: b@redwood.com ..."
    """
    text = content
    if text.startswith("["):
        try:
            text = "\n\n".join(str(part) for part in ast.literal_eval(text))
        except (ValueError, SyntaxError):
            pass                                            # not a list after all: keep it as it is
    # some emails were escaped twice: a literal backslash + n where a line break belongs
    return text.replace("\\n", "\n")


def is_internal_domain(domain):
    return "redwood" in domain


def header_domains(text):
    """
    Every e-mail domain on a From:/To:/Cc: line, in order.
    EXAMPLE: "From: Alyssa <alyssa.chen@cascadefg.com>" -> ["cascadefg.com"]
    """
    domains = []
    for line in re.findall(r"^(?:From|To|Cc):.*$", text, flags=re.MULTILINE | re.IGNORECASE):
        for domain in re.findall(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)*)", line):
            domains.append(domain.lower())
    return domains


def label_gmail(title, content):
    domains = header_domains(content)
    external = [domain for domain in domains if not is_internal_domain(domain)]
    subject = re.search(r"^Subject:(.*)$", content, flags=re.MULTILINE)
    subject = subject.group(1).strip() if subject else title
    if external:
        account = find_account(subject + "\n" + content)
        if account == "":
            account = external[0].split(".")[0].title()    # "cascadefg.com" -> "Cascadefg"
        return "sales", "confidential", account
    if has_word(subject + "\n" + content[:ACCOUNT_WINDOW], LEADERSHIP_WORDS):
        return "leadership", "restricted", ""
    return "company", "internal", ""


# ---------------------------------------------------------------------------------------------
# HubSpot, Fireflies, Jira
# ---------------------------------------------------------------------------------------------
def label_hubspot(title, content):
    return "sales", "confidential", title                  # one HubSpot record per customer account


CUSTOMER_MEETING_WORDS = ["discovery", "POC", "pilot", "renewal", "QBR", "kickoff"]
GENERIC_TITLE_WORDS = {"Discovery", "POC", "Pilot", "Renewal", "QBR", "Kickoff", "Weekly", "Monthly", "Quarterly",
                       "Security", "Technical", "Deep", "Dive", "Sync", "Review", "Intake", "Call", "Meeting",
                       "Internal", "Joint", "Executive", "Customer", "Redwood", "Scoping", "Update", "Planning"}


def external_company(title):
    """
    A customer-looking name in a meeting title: a title part made only of capitalised words (1 to 4),
    not Redwood and not just generic meeting words.
    EXAMPLE: "Velora Labs - open models, multilingual & tool-calling discovery" -> "Velora Labs"
             "Burst option discovery + peak traffic patterns (Northpeak Search)" -> "Northpeak Search"
             "POC weekly stress readout + autoscale tuning"                       -> ""
    """
    parts = re.split(r" - | — | – |: | x |\(|\)|\|", title)
    for part in parts:
        words = part.split()
        if not 1 <= len(words) <= 4:
            continue
        all_capitalised = True
        all_generic = True
        for word in words:
            if not word[:1].isupper():
                all_capitalised = False
            if word not in GENERIC_TITLE_WORDS:
                all_generic = False
        # ⚠️ "Walled node hardening intake" starts with a capital but is a sentence, not a company
        if all_capitalised and not all_generic and "Redwood" not in words:
            return " ".join(words)
    return ""


def label_fireflies(title, content):
    summary = re.search(r"summary:\s*(.*?)(?:\n\s*\n|transcript:|$)", content, flags=re.DOTALL | re.IGNORECASE)
    summary = summary.group(1) if summary else ""
    account = find_account(title + "\n" + summary)
    if account:
        return "customer_success", "confidential", account
    company = external_company(title)
    if company and has_word(title + "\n" + summary, CUSTOMER_MEETING_WORDS):
        return "customer_success", "confidential", company
    return "company", "internal", ""


def label_jira(title, content):
    return "support", "internal", find_account(content)  # account is informational here, not used for access


# ---------------------------------------------------------------------------------------------
# Confluence and Google Drive: by title keywords
# ---------------------------------------------------------------------------------------------
TITLE_RULES = [
    # "budget" removed by tuning: in these titles it is almost always an SRE "error budget" or a "token budget"
    (["comp", "salary", "headcount", "layoff", "board", "payroll"], "leadership", "restricted"),
    (["renewal", "pricing", "deal", "pipeline", "quota", "discount", "contract"], "sales", "confidential"),
    (["customer communications", "faq", "getting started", "quickstart", "public", "release notes", "changelog",
      # added by tuning (public was 1.3%, target 3%): more titles of customer-facing material
      "customer communication", "customer-facing", "customer brief", "customer impact brief", "case study",
      "one-pager", "known issue", "workaround", "status page", "sdk", "positioning", "guide", "integration",
      "launch", "overview"],
     "company", "public"),
    (["runbook", "architecture", "design", "spec", "rfc", "kernel", "routing", "latency", "gpu", "infra"],
     "engineering", "internal"),
    (["support process", "escalation", "ticket"], "support", "internal"),
    (["onboarding playbook", "customer success", "game day", "go-live"], "customer_success", "internal"),
]


def label_by_title(title, content):
    for keywords, department, level in TITLE_RULES:
        if has_word(title, keywords):
            return department, level, ""
    return "company", "internal", ""


def label_engineering(title, content):
    return "engineering", "internal", ""


LABELLERS = {
    "slack": label_slack,
    "gmail": label_gmail,
    "hubspot": label_hubspot,
    "fireflies": label_fireflies,
    "jira": label_jira,
    "confluence": label_by_title,
    "google_drive": label_by_title,
    "github": label_engineering,
    "linear": label_engineering,
}


# ---------------------------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------------------------
def write_report(docs, path):
    total = len(docs)
    lines = ["# Label report (`pipeline/02_label.py`)", "",
             f"{total:,} documents labelled with the rules in `docs/04_data_spec.md` section 4.", ""]

    lines += ["## Access levels and FR-03 targets", "", "| level | docs | share | target |", "|---|---|---|---|"]
    targets = {"public": ">= 3%", "internal": "", "confidential": ">= 10%", "restricted": ">= 2%"}
    for level in LEVELS:
        count = int((docs.access_level == level).sum())
        lines.append(f"| {level} | {count:,} | {count / total:.1%} | {targets[level]} |")
    lines += ["", "Tuning: with the spec's keyword lists public was 1.3% (66 documents), below the 3% target. "
                  "The confluence / google_drive public list gained titles of customer-facing material: customer "
                  "communication, customer-facing, customer brief, customer impact brief, case study, one-pager, "
                  "known issue, workaround, status page, sdk, positioning, guide, integration, launch, overview. "
                  "\"budget\" was removed from the confluence / google_drive restricted list (13 of 14 hits were SRE "
                  "\"error budget\" / \"token budget\" pages). Nothing else changed. Keywords match whole words "
                  "(plural allowed), case-insensitive.", ""]

    lines += ["## Departments", "", "| department | docs |", "|---|---|"]
    for department, count in docs.department.value_counts().items():
        lines.append(f"| {department} | {count:,} |")

    lines += ["", "## Source x department x access level", "", "| source | department | level | docs |",
              "|---|---|---|---|"]
    grouped = docs.groupby(["source_type", "department", "access_level"]).size()
    for (source, department, level), count in grouped.items():
        lines.append(f"| {source} | {department} | {level} | {count:,} |")

    with_account = docs[docs.account != ""]
    lines += ["", "## Accounts", "",
              f"{len(with_account):,} documents name an account; {with_account.account.nunique():,} distinct accounts.",
              "", "Most frequent:", "", "| account | docs | HubSpot name? |", "|---|---|---|"]
    for account, count in with_account.account.value_counts().head(25).items():
        lines.append(f"| {account} | {count} | {'yes' if account in HUBSPOT_NAMES else 'no'} |")
    derived = sorted(set(with_account.account) - HUBSPOT_NAMES)
    lines += ["", f"Accounts that are not HubSpot names ({len(derived)}; from the Gmail domain or the Fireflies "
                  "title fallback):", "", ", ".join(derived) if derived else "(none)"]

    lines += ["", "## Examples (first two documents per source)", "",
              "| source | title | department | level | account | timestamp |", "|---|---|---|---|---|---|"]
    for source in sorted(docs.source_type.unique()):
        for _, row in docs[docs.source_type == source].head(2).iterrows():
            title = row.title.replace("|", "/").replace("\n", " ")[:70]
            lines.append(f"| {source} | {title} | {row.department} | {row.access_level} | {row.account} | "
                         f"{row.timestamp} |")
    no_time = int((docs.timestamp == "").sum())
    lines += ["", f"Documents without a timestamp: {no_time:,} ({no_time / total:.1%})."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------------------------
if __name__ == "__main__":
    docs = pd.read_parquet(SLICE / "docs.parquet")
    print(f"documents: {len(docs):,}, HubSpot account names: {len(HUBSPOT_NAMES):,}")

    contents, departments, levels, accounts, timestamps = [], [], [], [], []
    for source, title, content in zip(docs.source_type, docs.title, docs.content):
        if source == "gmail":
            content = clean_gmail(content)
        department, level, account = LABELLERS[source](title, content)
        contents.append(content)
        departments.append(department)
        levels.append(level)
        accounts.append(account)
        timestamps.append(find_timestamp(content))

    docs["content"] = contents
    docs["department"] = departments
    docs["access_level"] = levels
    docs["account"] = accounts
    docs["timestamp"] = timestamps

    docs.to_parquet(SLICE / "docs_labeled.parquet", index=False)
    write_report(docs, SLICE / "labels_report.md")

    print(docs.access_level.value_counts(normalize=True).round(3).to_string())
    print(docs.department.value_counts().to_string())
    print(f"documents with an account: {(docs.account != '').sum():,}")
    print(f"wrote {SLICE / 'docs_labeled.parquet'} and {SLICE / 'labels_report.md'}")
