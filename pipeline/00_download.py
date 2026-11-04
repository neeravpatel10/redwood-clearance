"""
Step 0: download EnterpriseRAG-Bench (MIT license) from Hugging Face.
=====================================================================
EnterpriseRAG-Bench (Onyx + UC Berkeley, 2026) is the internal data of a made-up company, "Redwood Inference":
Slack, Gmail, Jira, Fireflies call transcripts, Confluence, Google Drive, HubSpot, GitHub and Linear.
Paper: https://arxiv.org/abs/2605.05253   Dataset: https://huggingface.co/datasets/onyx-dot-app/EnterpriseRAG-Bench

Run from the project folder:  python pipeline/00_download.py
Output: data/raw/documents.parquet (1.4 GB, 511,962 documents) and data/raw/questions.parquet (500 questions)

EXAMPLE: one row of documents.parquet
    doc_id      = "dsid_0dd4dcc9..."
    source_type = "slack"
    title       = "eng-infra"                      (for Slack, the title is the channel name)
    content     = "Sanaa (infra PM): Quick heads-up - we're opening two new Dedicated capacity SKUs..."
"""
from pathlib import Path

import requests

BASE = "https://huggingface.co/datasets/onyx-dot-app/EnterpriseRAG-Bench/resolve/main/data"
FILES = {
    "questions.parquet": f"{BASE}/questions/test.parquet",
    "documents.parquet": f"{BASE}/documents/test.parquet",
}
RAW = Path("data/raw")


def download(url, target):
    """Stream one file to disk in 8 MB pieces (the documents file is too big to hold in memory twice)."""
    with requests.get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        with open(target, "wb") as f:
            for piece in response.iter_content(chunk_size=8 * 1024 * 1024):
                f.write(piece)


RAW.mkdir(parents=True, exist_ok=True)
for name, url in FILES.items():
    target = RAW / name
    if target.exists():
        print(f"{name}: already there, skipped")
        continue
    print(f"{name}: downloading ...")
    download(url, target)
    print(f"{name}: {target.stat().st_size / 1e6:.0f} MB")
