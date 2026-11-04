"""
The answer step: gate, prompt, Gemini, and the checks done in CODE after the LLM (never trust the model alone).
==============================================================================================================
    no_answer_gate(ranked)             best rerank score below NO_ANSWER_THRESHOLD -> refuse, skip the LLM (FR-34)
    build_prompt(question, context)    numbered chunks [1]..[6] + rules
    ask_gemini(prompt)                 gemini-flash-lite-latest, temperature 0, JSON schema GeminiAnswer (FR-40)
    ask_llama(prompt)                  local Ollama llama3.1:8b, same JSON schema
    ask_llm(prompt, choice)            the chosen model; falls back to llama3.1:8b when Gemini fails
    check_citations(result, context)   drop cited ids that were not in the context; [n] markers match sources (FR-41)
    confidential_warning(cited)        the banner when a cited chunk is confidential or restricted (FR-42)
    make_sources(cited)                the source cards: chunk_id, doc_id, title, ..., snippet (FR-43)

EXAMPLE (context = 6 chunks, the model cites chunk 2 and a made-up id):
    result = {"answer": "Uploads are limited to 10 MiB per file [2].",
              "cited_chunk_ids": ["dsid_ae06...::05", "dsid_fake::00"], "not_found": False}
    check_citations(result, context)
        -> {"answer": "Uploads are limited to 10 MiB per file [2].", "not_found": False,
            "cited": [(2, <chunk dsid_ae06...::05>)], "dropped": ["dsid_fake::00"]}
"""
import re
import time

import ollama
from google import genai
from pydantic import BaseModel

from app import config

_client = {}


class GeminiAnswer(BaseModel):
    """The JSON shape Gemini must return (response_schema)."""
    answer: str
    cited_chunk_ids: list[str]
    not_found: bool


def gemini():
    """One Gemini client for the whole process."""
    if "client" not in _client:
        # timeout (ms): a slow Gemini raises after 20 s, so ask_llm falls back to the local model instead of waiting
        _client["client"] = genai.Client(api_key=config.GEMINI_API_KEY, http_options={"timeout": 20_000})
    return _client["client"]


def no_answer_gate(ranked, threshold=None):
    """
    (passed, best score). An empty list never passes.
    EXAMPLE: no_answer_gate([{"rerank_score": 3.2}, ...], threshold=-5.0) -> (True, 3.2)
    """
    if threshold is None:
        threshold = config.NO_ANSWER_THRESHOLD
    if len(ranked) == 0:
        return False, None
    best = ranked[0]["rerank_score"]
    return best >= threshold, best


PROMPT_RULES = """You answer questions for employees of Redwood Inference, using ONLY the numbered context chunks below.

Rules:
- Use only facts written in the context chunks. Do not use outside knowledge.
- After every sentence that uses a chunk, put its number in square brackets, one number per bracket: [1] or [2][4].
- In cited_chunk_ids, list the chunk_id of every chunk you cited.
- If the chunks disagree (different numbers, dates or decisions), say so and cite each side.
- If the context answers the question only in part, answer that part with citations and say what is missing.
- Only if no chunk is about the question at all, set not_found to true, cite nothing, and answer
  "I don't know based on the documents you can access."
- Never mention or guess at documents that are not in the context.
- Give a COMPLETE answer: cover every part of the question and include the exact numbers, names, dates,
  thresholds and owners that the chunks state. Do not summarise vaguely.
- At most 8 sentences."""
# The "COMPLETE answer" rule was measured on the 30-question eval sample with llama3.1:8b (2026-11-04):
# fact coverage 0.375 -> 0.400, citations still 100% valid, no-answer questions still all refused.
# Also tried: 8 context chunks instead of 6 (0.402, no real gain) and gemma4 (refused almost everything).


def build_prompt(question, context):
    """
    The rules, then each chunk with its number and labels, then the question.
    EXAMPLE of one chunk block:
        [2] chunk_id: dsid_ae06...::05 | source: linear | date: 2025-03-02
        Multipart upload support | part 2
        The default max_file_size is 10 MiB ...
    """
    parts = [PROMPT_RULES, "", "Context chunks:"]
    for n, chunk in enumerate(context, start=1):
        parts.append(f"[{n}] chunk_id: {chunk['chunk_id']} | source: {chunk['source']} | date: {chunk['timestamp']}")
        parts.append(chunk["text"])
        parts.append("")
    parts.append(f"Question: {question}")
    # ⚠️ repeat the citation rule AFTER the question: small local models forget rules from the top of a long
    #    prompt, answer without citations, and an uncited answer becomes a refusal in check_citations
    parts.append("")
    parts.append("Reminder: put the chunk number in brackets, like [1], after every sentence, and list the chunk_id "
                 "of every chunk you used in cited_chunk_ids.")
    return "\n".join(parts)


def ask_gemini(prompt, schema=GeminiAnswer, retries=5):
    """
    Call Gemini with a JSON schema (default GeminiAnswer); returns a dict, e.g. {answer, cited_chunk_ids, not_found}.
    Retries with a growing pause on rate limits (429) and overload (503). The eval passes its own judge schema.
    """
    for attempt in range(retries):
        try:
            response = gemini().models.generate_content(
                model=config.LLM_MODEL,
                contents=prompt,
                config={"response_mime_type": "application/json", "response_schema": schema,
                        "temperature": 0},
            )
            return response.parsed.model_dump()
        except Exception as error:      # the SDK raises different classes per status; check the text
            message = str(error)
            busy = "429" in message or "503" in message or "RESOURCE_EXHAUSTED" in message or "UNAVAILABLE" in message
            if not busy or attempt == retries - 1:
                raise
            time.sleep(5 * (attempt + 1))


class LlamaAnswer(BaseModel):
    """What the local model returns: chunk NUMBERS (1-6), not the long chunk ids."""
    answer: str
    cited_chunks: list[int]
    not_found: bool


def ask_llama(prompt):
    """
    Same contract as ask_gemini, on the local Ollama model (the JSON schema is passed as `format`).
    ⚠️ an 8B model answers correctly but leaves cited_chunk_ids empty (ids like "dsid_0001...::05" are hard to
       copy), and check_citations turns an uncited answer into a refusal. So it cites chunk numbers, and they are
       added to the text as [n] markers, which check_citations already understands.

    EXAMPLE: {"answer": "Valid for 18 months.", "cited_chunks": [1], "not_found": false}
          -> {"answer": "Valid for 18 months. [1]", "cited_chunk_ids": [], "not_found": False}
    """
    prompt = prompt + "\nIn cited_chunks, list the numbers of the chunks you used, for example [1, 3]."
    response = ollama.chat(model=config.LOCAL_LLM_MODEL, messages=[{"role": "user", "content": prompt}],
                           format=LlamaAnswer.model_json_schema(),
                           options={"temperature": 0, "num_ctx": 8192, "num_predict": 800, "repeat_penalty": 1.1})
    # ⚠️ num_ctx: Ollama's default context window is small and silently cuts the START of a long prompt
    # ⚠️ num_predict: a small model can get stuck repeating itself (seen: a 400,000-character answer); the cap stops
    #    it, and the cut-off JSON is then invalid, so it becomes the refusal below instead of a crash
    try:
        result = LlamaAnswer.model_validate_json(response.message.content)
    except ValueError:                       # pydantic's ValidationError is a ValueError
        return {"answer": config.REFUSAL, "cited_chunk_ids": [], "not_found": True}
    text = result.answer
    for n in result.cited_chunks:
        if f"[{n}]" not in text:
            text = text.rstrip() + f" [{n}]"
    return {"answer": text, "cited_chunk_ids": [], "not_found": result.not_found}


def ask_llm(prompt, choice="gemini"):
    """
    Answer with the chosen model. Returns (answer dict, model actually used, fallback reason or None).
    ⚠️ if Gemini fails (free quota used up, overload, network), answer with the local model instead of failing.

    EXAMPLE: ask_llm(prompt, "gemini") -> ({...}, "gemini-flash-lite-latest", None)
             Gemini quota gone            -> ({...}, "llama3.1:8b", "ClientError: 429 RESOURCE_EXHAUSTED ...")
    """
    if choice == "llama":
        return ask_llama(prompt), config.LOCAL_LLM_MODEL, None
    try:
        return ask_gemini(prompt, retries=2), config.LLM_MODEL, None
    except Exception as error:
        reason = f"{type(error).__name__}: {str(error)[:200]}"
        return ask_llama(prompt), config.LOCAL_LLM_MODEL, reason


MARKER = re.compile(r"\[(\d+)\]")


def check_citations(result, context):
    """
    Keep only citations that point into the context; make the [n] markers in the text and the sources agree.
      - a cited id that is not one of the context chunk ids is dropped (the model made it up)
      - a marker [n] outside 1..len(context) is removed from the text and counted as dropped
      - a valid cited id without a marker in the text gets its marker appended, so every source shows in the text
      - no valid citation left and not_found is False -> the refusal (FR-41). not_found True -> the refusal too.
    Returns {"answer", "not_found", "cited": [(n, chunk), ...] sorted by n, "dropped": [...]}.
    """
    numbers_by_id = {}
    for n, chunk in enumerate(context, start=1):
        numbers_by_id[chunk["chunk_id"]] = n

    dropped = []
    cited_numbers = set()
    for chunk_id in result["cited_chunk_ids"]:
        if chunk_id in numbers_by_id:
            cited_numbers.add(numbers_by_id[chunk_id])
        else:
            dropped.append(chunk_id)

    text = result["answer"]
    for marker in MARKER.findall(text):
        n = int(marker)
        if 1 <= n <= len(context):
            cited_numbers.add(n)
        else:
            text = text.replace(f"[{n}]", "")
            dropped.append(f"[{n}]")

    if result["not_found"] or len(cited_numbers) == 0:
        return {"answer": config.REFUSAL, "not_found": True, "cited": [], "dropped": dropped}

    for n in sorted(cited_numbers):
        if f"[{n}]" not in text:
            text = text.rstrip() + f" [{n}]"
    cited = [(n, context[n - 1]) for n in sorted(cited_numbers)]
    return {"answer": text.strip(), "not_found": False, "cited": cited, "dropped": dropped}


def confidential_warning(cited):
    """
    The banner text when any cited chunk is confidential or restricted, else None (FR-42).
    EXAMPLE: -> "Contains confidential information: confidential (hubspot, gmail). Do not share outside sales."
    """
    levels = []
    sources = []
    departments = []
    for _n, chunk in cited:
        if chunk["access_level"] not in ("confidential", "restricted"):
            continue
        if chunk["access_level"] not in levels:
            levels.append(chunk["access_level"])
        if chunk["source"] not in sources:
            sources.append(chunk["source"])
        if chunk["department"] not in departments:
            departments.append(chunk["department"])
    if len(levels) == 0:
        return None
    return (f"Contains confidential information: {', '.join(levels)} ({', '.join(sources)}). "
            f"Do not share outside {', '.join(departments)}.")


def make_sources(cited):
    """The source cards for the answer (FR-43): only chunks that were in the user's context and are cited."""
    sources = []
    for n, chunk in cited:
        sources.append({
            "n": n, "chunk_id": chunk["chunk_id"], "doc_id": chunk["doc_id"], "title": chunk["title"],
            "source": chunk["source"], "access_level": chunk["access_level"], "account": chunk["account"],
            "timestamp": chunk["timestamp"], "snippet": chunk["text"][:config.SNIPPET_CHARS],
        })
    return sources
