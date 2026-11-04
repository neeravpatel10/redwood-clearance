"""
The trace of one question: every stage with its duration and key numbers, saved to backend/traces/traces.jsonl.
===============================================================================================================
The same stage dicts are streamed to the browser (server-sent events) and stored, so the live panel in /chat and
the /traces/[id] page show exactly the same thing.

EXAMPLE:
    trace = Trace(user="ae", question="What did Satellite Grove ask for?")
    started = time.perf_counter()
    ...search...
    trace.stage("dense", started, {"count": 30, "top": [...], "filter": {...}})
        -> {"trace_id": "t_20261104_153012_ab12", "stage": "dense", "ms": 180, "data": {...}}  (trace_id on the 1st only)
    trace.answer = {...}; trace.save()
    one line in traces.jsonl:
        {"trace_id", "user", "question", "time", "total_ms", "not_found", "stages": [...], "answer": {...}}
"""
import json
import secrets
import time
from datetime import datetime, timezone

from app import config


def new_trace_id():
    """EXAMPLE: "t_20261104_153012_ab12" (UTC time + 4 random hex characters)"""
    now = datetime.now(timezone.utc)
    return f"t_{now.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(2)}"


def ms_since(started):
    """Milliseconds since a time.perf_counter() value, rounded to a whole number."""
    return round((time.perf_counter() - started) * 1000)


class Trace:
    def __init__(self, user, question):
        self.trace_id = new_trace_id()
        self.user = user
        self.question = question
        self.time = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.started = time.perf_counter()
        self.stages = []
        self.answer = None

    def stage(self, name, started, data):
        """Record one finished stage and return it as the event to stream. The first one carries the trace id."""
        event = {"stage": name, "ms": ms_since(started), "data": data}
        if len(self.stages) == 0:
            event = {"trace_id": self.trace_id, **event}
        self.stages.append(event)
        return event

    def total_ms(self):
        return ms_since(self.started)

    def save(self):
        record = {
            "trace_id": self.trace_id, "user": self.user, "question": self.question, "time": self.time,
            "total_ms": self.answer["timings"]["total_ms"] if self.answer else self.total_ms(),
            "not_found": self.answer["not_found"] if self.answer else True,
            "stages": self.stages, "answer": self.answer,
        }
        config.TRACES_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(config.TRACES_FILE, "a", encoding="utf-8") as file:
            file.write(json.dumps(record) + "\n")
        return record


def load_traces():
    """Every saved trace, oldest first ([] if none yet)."""
    if not config.TRACES_FILE.exists():
        return []
    traces = []
    for line in config.TRACES_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            traces.append(json.loads(line))
    return traces
