// POST /ask as a stream: reads the server-sent events with fetch + ReadableStream and hands them to React.
//
// ⚠️ The browser's EventSource cannot send a POST body or an Authorization header, so we read the stream by hand.
//
// EXAMPLE (events in order, one per finished pipeline stage):
//   stage {stage: "filter", ms: 1}  -> stage {stage: "dense", ms: 180} -> ... -> answer {...} -> done {}

import { useState } from "react";
import { apiFetch, errorMessage, type AnswerEvent, type StageEvent } from "./api";
import { parseFrame, splitFrames } from "./sse";

export type AskHandlers = {
  onStage: (stage: StageEvent) => void;
  onAnswer: (answer: AnswerEvent) => void;
  onError: (message: string) => void;
};

/** Send the question and call a handler for each event the moment its frame arrives. */
export type LlmChoice = "gemini" | "llama";

export async function askStream(question: string, handlers: AskHandlers, model: LlmChoice = "llama"): Promise<void> {
  const response = await apiFetch("/ask", { method: "POST", body: JSON.stringify({ question, model }) });
  if (!response.body) {
    throw new Error("The /ask response has no body to stream.");
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      break;
    }
    // ⚠️ a network chunk can end in the middle of a frame: keep the unfinished rest for the next read
    const { frames, rest } = splitFrames(buffer + value);
    buffer = rest;
    for (const frame of frames) {
      const message = parseFrame(frame);
      if (message === null) {
        continue;
      }
      if (message.event === "stage") {
        handlers.onStage(message.data as StageEvent);
      } else if (message.event === "answer") {
        handlers.onAnswer(message.data as AnswerEvent);
      } else if (message.event === "error") {
        handlers.onError((message.data as { message: string }).message);
      } else if (message.event === "done") {
        return;
      }
    }
  }
}

/** React state around askStream: the trace rows, the answer, errors and a running flag. */
export function useAskStream() {
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [answer, setAnswer] = useState<AnswerEvent | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [traceId, setTraceId] = useState<string | null>(null);

  async function ask(question: string, model: LlmChoice = "llama") {
    setStages([]);
    setAnswer(null);
    setError(null);
    setTraceId(null);
    setRunning(true);
    try {
      await askStream(question, {
        onStage: (stage) => {
          if (stage.trace_id) {
            setTraceId(stage.trace_id);
          }
          // append, so each row appears as its event arrives
          setStages((previous) => [...previous, stage]);
        },
        onAnswer: (event) => {
          setTraceId(event.trace_id);
          setAnswer(event);
        },
        onError: (message) => setError(message),
      }, model);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setRunning(false);
    }
  }

  return { stages, answer, error, running, traceId, ask };
}
