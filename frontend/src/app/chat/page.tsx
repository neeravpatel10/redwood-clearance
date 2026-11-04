// /chat: the main demo page. Left: question box, 4 example chips for this persona, and the answer card.
// Right: the live trace, one row per pipeline stage, appearing as the server-sent events arrive.
"use client";

import { useState } from "react";
import Link from "next/link";
import { useUser } from "@/components/AppShell";
import AnswerCard from "@/components/AnswerCard";
import TracePanel from "@/components/TracePanel";
import { Card, ErrorNote } from "@/components/ui";
import { type LlmChoice, useAskStream } from "@/lib/askStream";
import { EXAMPLE_QUESTIONS, KIND_LABEL } from "@/lib/exampleQuestions";

export default function ChatPage() {
  const user = useUser();
  const { stages, answer, error, running, traceId, ask } = useAskStream();
  const [question, setQuestion] = useState("");
  const [model, setModel] = useState<LlmChoice>("llama");
  const examples = EXAMPLE_QUESTIONS[user.key] || [];

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (question.trim() !== "" && !running) {
      ask(question.trim(), model);
    }
  }

  function askExample(text: string) {
    setQuestion(text);
    ask(text, model);
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="min-w-0 space-y-4">
        <Card>
          <form onSubmit={submit} className="space-y-3">
            <label htmlFor="question" className="block text-sm font-medium">
              Ask a question as {user.display_name}{" "}
              <span className="font-normal text-muted">({user.role})</span>
            </label>
            <textarea
              id="question"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              rows={3}
              className="w-full rounded border border-line bg-bg p-2"
              placeholder="e.g. What is included when a customer upgrades to Redwood Private?"
            />
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="submit"
                disabled={running || question.trim() === ""}
                className="rounded bg-accent px-4 py-2 font-medium text-white disabled:opacity-60"
              >
                {running ? "Asking..." : "Ask"}
              </button>
              <label htmlFor="model" className="text-sm text-muted">
                Model
              </label>
              <select
                id="model"
                value={model}
                onChange={(e) => setModel(e.target.value as LlmChoice)}
                disabled={running}
                className="rounded border border-line bg-bg px-2 py-1.5 text-sm"
              >
                <option value="llama">Llama 3.1 8B (local)</option>
                <option value="gemini">Gemini (falls back to Llama if it fails)</option>
              </select>
            </div>
          </form>
          <div className="mt-3 flex flex-wrap gap-2">
            {examples.map((example) => (
              <button
                key={example.kind}
                onClick={() => askExample(example.question)}
                disabled={running}
                className="max-w-full rounded-full border border-line px-3 py-1 text-left text-xs hover:bg-accent-soft disabled:opacity-60"
              >
                <span className="font-semibold text-accent-text">{KIND_LABEL[example.kind]}:</span> {example.question}
              </button>
            ))}
          </div>
        </Card>

        {error ? <ErrorNote message={error} /> : null}
        {answer ? <AnswerCard answer={answer} /> : null}
      </div>

      <Card className="min-w-0 self-start">
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 className="font-semibold">Live trace</h2>
          {traceId && !running ? (
            <Link href={`/traces/${traceId}`} className="text-sm text-accent-text underline">
              Open full trace
            </Link>
          ) : null}
        </div>
        {stages.length === 0 && !running ? (
          <p className="text-sm text-muted">Ask a question to watch each pipeline stage run.</p>
        ) : (
          <TracePanel stages={stages} running={running} />
        )}
      </Card>
    </div>
  );
}
