"""
Step 3: split every labelled document into chunks that follow its source's own structure.
=========================================================================================
A fixed 1,000-character window cuts an email in the middle of a sentence and glues the next email to it.
Each source already has natural pieces, so we split there (docs/04_data_spec.md section 5):

    gmail        one email per chunk (split at every "From:" header line); long emails split by paragraphs
    slack        consecutive messages packed up to about 1,200 characters (a message is never split)
    fireflies    the "summary:" block as one chunk, then the transcript in about 1,200-character windows
    confluence   one chunk per "h1." / "h2." section
    everything   paragraphs packed up to about 1,200 characters
    else

Then two clean-up passes: any piece over 1,800 characters is split again (paragraph, then line, then sentence
boundaries), and pieces under 80 characters are merged into their neighbour.
Every chunk starts with a header line "<title> | <part>" so the chunk still says where it comes from when it is
read on its own (by the embedder, by BM25, by the LLM). Every chunk inherits its document's labels.

Run from the project folder:  python pipeline/03_chunk.py      (a few seconds)
Input : data/slice/docs_labeled.parquet
Output: data/processed/chunks.parquet
        (chunk_id, doc_id, text, source, title, department, access_level, account, timestamp, why)

EXAMPLE: one chunk of a Gmail thread
    chunk_id = "dsid_0a1b...::01"
    text     = "Escalation: Rollback guarantees + upgrade support coverage ... | email 2\nFrom: Markus Klein <...>"
"""
import re
from pathlib import Path

import pandas as pd

SLICE = Path("data/slice")
PROCESSED = Path("data/processed")
TARGET_CHARS = 1200          # pack pieces up to about this size
MAX_PIECE_CHARS = 1800       # anything longer is split again
MIN_PIECE_CHARS = 80         # anything shorter is merged into its neighbour
MAX_TITLE_CHARS = 150        # some Slack "titles" are whole thread summaries; keep the header short
LABEL_COLUMNS = ["source", "title", "department", "access_level", "account", "timestamp", "why"]


# ---------------------------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------------------------
def pack(units, limit=TARGET_CHARS, joiner="\n"):
    """
    Glue consecutive units together while the result stays under `limit` characters.
    A unit is never cut here (a unit longer than `limit` becomes a piece of its own).
    EXAMPLE: pack(["a" * 700, "b" * 400, "c" * 300]) -> ["aaa...\nbbb...", "ccc..."]
    """
    pieces = []
    current = ""
    for unit in units:
        if current == "":
            current = unit
        elif len(current) + len(joiner) + len(unit) <= limit:
            current = current + joiner + unit
        else:
            pieces.append(current)
            current = unit
    if current != "":
        pieces.append(current)
    return pieces


def split_long(text):
    """
    Split a piece longer than 1,800 characters at the gentlest boundary that works:
    paragraphs, then lines, then sentences, and as a last resort a hard cut.
    EXAMPLE: a 4,000-character email with 6 paragraphs -> 3 pieces of about 1,200 characters
    """
    if len(text) <= MAX_PIECE_CHARS:
        return [text]
    for pattern in [r"\n\s*\n", r"\n", r"(?<=[.!?])\s+"]:
        units = [unit.strip() for unit in re.split(pattern, text) if unit.strip()]
        if len(units) > 1:
            pieces = []
            for piece in pack(units, joiner="\n"):
                pieces.extend(split_long(piece))     # a single unit can still be too long: go one level finer
            return pieces
    # ⚠️ one endless "word" (a base64 blob, a minified log line): cut it, or the chunk breaks the size limit
    return [text[start:start + TARGET_CHARS] for start in range(0, len(text), TARGET_CHARS)]


def merge_small(parts):
    """
    Merge (part_name, text) pieces under 80 characters into the previous piece (or the next one if first).
    EXAMPLE: [("email 1", "Thanks!"), ("email 2", "From: ... 900 characters")]
             -> [("email 1", "Thanks!\nFrom: ... 900 characters")]
    """
    merged = []
    for name, text in parts:
        if merged and (len(text) < MIN_PIECE_CHARS or len(merged[-1][1]) < MIN_PIECE_CHARS) \
                and len(merged[-1][1]) + 1 + len(text) <= MAX_PIECE_CHARS:
            previous_name, previous_text = merged[-1]
            merged[-1] = (previous_name, previous_text + "\n" + text)
        else:
            merged.append((name, text))
    return merged


def paragraphs(text):
    return [paragraph.strip() for paragraph in re.split(r"\n\s*\n", text) if paragraph.strip()]


# ---------------------------------------------------------------------------------------------
# One splitter per source: each returns a list of (part_name, text)
# ---------------------------------------------------------------------------------------------
def split_gmail(content):
    # ⚠️ split BEFORE each "From:" line (lookahead), so the header stays with its own email
    emails = [email.strip() for email in re.split(r"(?m)^(?=From:)", content) if email.strip()]
    return [(f"email {number}", email) for number, email in enumerate(emails, start=1)]


def split_slack(content):
    messages = [line.strip() for line in content.split("\n") if line.strip()]
    parts = []
    first = 1
    for piece in pack(messages):
        count = piece.count("\n") + 1
        parts.append((f"messages {first}-{first + count - 1}", piece))
        first += count
    return parts


def split_fireflies(content):
    match = re.search(r"summary:(.*?)(?=\ntranscript:)", content, flags=re.DOTALL | re.IGNORECASE)
    if not match:
        return split_paragraphs(content)
    parts = [("summary", "summary:" + match.group(1).rstrip())]
    transcript = content[match.end():]
    lines = [line.strip() for line in transcript.split("\n") if line.strip()]
    for number, window in enumerate(pack(lines), start=1):
        parts.append((f"transcript {number}", window))
    return parts


def split_confluence(content):
    sections = [section.strip() for section in re.split(r"(?m)^(?=h[12]\. )", content) if section.strip()]
    if len(sections) <= 1:
        return split_paragraphs(content)
    parts = []
    for section in sections:
        heading = section.split("\n")[0]
        if heading.startswith("h1. ") or heading.startswith("h2. "):
            name = heading[4:].strip()[:60]
        else:
            name = "intro"
        parts.append((name, section))
    return parts


def split_paragraphs(content):
    return [(f"part {number}", piece) for number, piece in enumerate(pack(paragraphs(content)), start=1)]


SPLITTERS = {
    "gmail": split_gmail,
    "slack": split_slack,
    "fireflies": split_fireflies,
    "confluence": split_confluence,
}


def chunk_document(doc):
    """
    All chunks of one document, as dicts ready for the chunks table.
    EXAMPLE: a confluence page with 4 h1./h2. sections -> 4 chunks "<title> | Purpose", "<title> | Timing", ...
    """
    splitter = SPLITTERS.get(doc["source_type"], split_paragraphs)
    parts = []
    for name, text in splitter(doc["content"]):
        pieces = split_long(text)
        for number, piece in enumerate(pieces, start=1):
            part_name = name if len(pieces) == 1 else f"{name} ({number}/{len(pieces)})"
            parts.append((part_name, piece))
    parts = merge_small(parts)

    title = " ".join(doc["title"].split())[:MAX_TITLE_CHARS]
    chunks = []
    for number, (name, text) in enumerate(parts):
        chunks.append({
            "chunk_id": f"{doc['doc_id']}::{number:02d}",
            "doc_id": doc["doc_id"],
            "text": f"{title} | {name}\n{text}",
            "source": doc["source_type"],
            "title": doc["title"],
            "department": doc["department"],
            "access_level": doc["access_level"],
            "account": doc["account"],
            "timestamp": doc["timestamp"],
            "why": doc["why"],
        })
    return chunks


if __name__ == "__main__":
    docs = pd.read_parquet(SLICE / "docs_labeled.parquet")
    rows = []
    for doc in docs.to_dict("records"):
        rows.extend(chunk_document(doc))
    chunks = pd.DataFrame(rows)

    PROCESSED.mkdir(parents=True, exist_ok=True)
    chunks.to_parquet(PROCESSED / "chunks.parquet", index=False)

    lengths = chunks.text.str.len()
    print(f"documents: {len(docs):,} -> chunks: {len(chunks):,}")
    print(f"chunk length: mean {lengths.mean():.0f}, max {lengths.max()}, min {lengths.min()}")
    print(chunks.groupby("source").size().to_string())
    print(f"wrote {PROCESSED / 'chunks.parquet'}")
