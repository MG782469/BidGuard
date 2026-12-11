import { useMutation } from "@tanstack/react-query";
import { Bot, FileText, Scale, Send } from "lucide-react";
import { useState, type FormEvent } from "react";
import { bidsApi, documentsApi } from "../../api/endpoints";
import type { CopilotAnswer } from "../../api/types";
import { Badge, Button, Card, FormError } from "../ui";

const SUGGESTIONS = [
  "Why is this bid not compliant?",
  "What turnover did the bidder report?",
  "Which requirements need manual review and why?",
];

/** Retrieval-augmented copilot scoped to this tender and this bid only. It explains; it never decides. */
export function CopilotPanel({ bidId }: { bidId: string }) {
  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<{ q: string; a: CopilotAnswer }[]>([]);
  const ask = useMutation({
    mutationFn: (q: string) => bidsApi.copilot(bidId, q),
    onSuccess: (a, q) => {
      setHistory((h) => [{ q, a }, ...h].slice(0, 5));
      setQuestion("");
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (question.trim().length >= 3) ask.mutate(question.trim());
  };

  return (
    <Card title={<h2 className="flex items-center gap-2 text-base font-semibold"><Bot className="size-5 text-saffron-500" /> Evidence copilot</h2>}>
      <form onSubmit={submit} className="flex gap-2">
        <input
          className="min-w-0 flex-1 rounded-lg border border-ink-100 px-3 py-2 text-sm focus:border-saffron-500 focus:outline-none"
          placeholder="Ask about this bid's evidence"
          value={question}
          maxLength={500}
          onChange={(e) => setQuestion(e.target.value)}
          aria-label="Question for the copilot"
        />
        <Button type="submit" size="sm" loading={ask.isPending} aria-label="Ask"><Send className="size-4" /></Button>
      </form>
      {history.length === 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {SUGGESTIONS.map((s) => (
            <button key={s} type="button" onClick={() => ask.mutate(s)}
              className="rounded-full border border-ink-100 px-2.5 py-1 text-xs text-ink-700 hover:border-saffron-500 hover:text-saffron-600">
              {s}
            </button>
          ))}
        </div>
      )}
      <FormError error={ask.error} />
      <ul className="mt-4 space-y-4">
        {history.map(({ q, a }, i) => (
          <li key={i} className="space-y-2">
            <p className="text-sm font-medium">{q}</p>
            <p className="whitespace-pre-line text-sm text-ink-800">{a.answer}</p>
            <div className="flex flex-wrap gap-1.5">
              {a.citations.map((c) => (
                <button key={c.chunkId} type="button" title={c.text}
                  onClick={() => c.documentId && documentsApi.open(c.documentId)}
                  className="inline-flex max-w-full items-center gap-1 rounded-md bg-ink-50 px-2 py-1 text-xs text-ink-800 hover:text-saffron-600">
                  {c.scope === "verdict" ? <Scale className="size-3.5" /> : <FileText className="size-3.5" />}
                  <span className="truncate">
                    {c.scope === "verdict" ? c.chunkId : `${c.fileName ?? c.scope}${c.page ? ` p.${c.page}` : ""}`}
                  </span>
                </button>
              ))}
            </div>
            <Badge tone="neutral">{a.engine === "llm" ? "LLM answer, cited" : "Extractive answer (offline)"}</Badge>
          </li>
        ))}
      </ul>
      <p className="mt-4 text-xs text-ink-700">
        Answers use only this tender and this bid's documents. Identifiers are redacted before any model call. The copilot explains; the rule engine and the officer decide.
      </p>
    </Card>
  );
}
