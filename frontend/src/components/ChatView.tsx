import { useCallback, useEffect, useRef, useState } from "react";
import {
  Audit,
  Citation,
  CreateSessionResponse,
  Message as MessageType,
  sendMessage,
  StreamEvent,
} from "../api";
import Message from "./Message";
import CitationViewer from "./CitationViewer";
import LiveProgress, { Phase, RateLimit, Step } from "./LiveProgress";
import { labelForTool } from "./ToolLabel";

interface Props {
  session: CreateSessionResponse;
  initialMessages?: MessageType[];
}

export default function ChatView({ session, initialMessages = [] }: Props) {
  const [messages, setMessages] = useState<MessageType[]>(initialMessages);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState<Phase>(null);
  const [steps, setSteps] = useState<Step[]>([]);
  const [toolBudget, setToolBudget] = useState<{ used: number; total: number } | null>(null);
  const [rateLimit, setRateLimit] = useState<RateLimit | null>(null);
  const [partialAnswer, setPartialAnswer] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [viewer, setViewer] = useState<Citation | null>(null);

  const scrollerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollerRef.current?.scrollTo({
      top: scrollerRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [messages, steps, partialAnswer, rateLimit]);

  const openCitation = useCallback((c: Citation) => setViewer(c), []);

  function resetLive() {
    setPhase(null);
    setSteps([]);
    setToolBudget(null);
    setRateLimit(null);
    setPartialAnswer(null);
  }

  async function submit() {
    const content = input.trim();
    if (!content || busy) return;
    setInput("");
    setBusy(true);
    setError(null);
    resetLive();
    // Optimistic phase — the backend's `phase` event arrives ~1-2s later
    // (network + first model call). Showing the chip immediately means the
    // user never sees an empty box.
    setPhase("investigating");

    setMessages((prev) => [
      ...prev,
      {
        id: crypto.randomUUID(),
        role: "user",
        content,
        citations: [],
        ts: new Date().toISOString(),
      },
    ]);

    let answerText = "";
    let answerCitations: Citation[] = [];
    let audit: Audit | null = null;
    let assistantId = "";

    try {
      await sendMessage(session.session_id, content, (e: StreamEvent) => {
        switch (e.kind) {
          case "phase":
            setPhase(e.data.phase);
            break;
          case "tool_use": {
            const { name, input: args, tool_use_id, tool_calls_used, tool_calls_budget } = e.data;
            const label = labelForTool(name, args);
            const key = tool_use_id ?? `${Date.now()}-${name}`;
            setSteps((prev) => [
              ...prev,
              {
                key,
                verb: label.verb,
                target: label.target,
                category: label.category,
                source: "investigator",
                done: false,
              },
            ]);
            if (tool_calls_used != null && tool_calls_budget != null) {
              setToolBudget({ used: tool_calls_used, total: tool_calls_budget });
            }
            break;
          }
          case "tool_result": {
            const { tool_use_id, preview } = e.data;
            setSteps((prev) =>
              prev.map((s) =>
                s.key === tool_use_id ? { ...s, done: true, resultPreview: preview } : s
              )
            );
            break;
          }
          case "audit_tool_use": {
            const label = labelForTool(e.data.name, e.data.input);
            setSteps((prev) => [
              ...prev,
              {
                key: `audit-${Date.now()}-${e.data.name}`,
                verb: label.verb,
                target: label.target,
                category: label.category,
                source: "critic",
                done: true, // backend doesn't emit a result event for critic tools yet
              },
            ]);
            break;
          }
          case "rate_limit":
            setRateLimit({
              delay: e.data.delay,
              reason: e.data.reason || "rate limit",
              attempt: e.data.attempt,
              startedAt: Date.now(),
            });
            // Auto-clear after delay completes.
            setTimeout(() => setRateLimit(null), (e.data.delay + 1) * 1000);
            break;
          case "status":
            // Surface generic status as a transient step.
            setSteps((prev) => [
              ...prev,
              {
                key: `status-${Date.now()}`,
                verb: e.data.message,
                target: "",
                category: "explore",
                source: "investigator",
                done: true,
              },
            ]);
            break;
          case "answer":
            answerText = e.data.text;
            answerCitations = e.data.citations;
            setPartialAnswer(answerText);
            break;
          case "audit":
            assistantId = e.data.message_id;
            audit = e.data.audit;
            break;
          case "done":
            if (assistantId && answerText) {
              setMessages((prev) => [
                ...prev,
                {
                  id: assistantId,
                  role: "assistant",
                  content: answerText,
                  citations: answerCitations,
                  audit,
                  ts: new Date().toISOString(),
                },
              ]);
            }
            resetLive();
            break;
          case "error":
            setError(e.data.message);
            break;
        }
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "stream failed");
    } finally {
      setBusy(false);
    }
  }

  const live = busy || steps.length > 0 || partialAnswer !== null;

  return (
    <div className="h-full flex">
      <div className="flex-1 min-w-0 flex flex-col border-r border-ink-800">
        <div className="px-6 py-3 border-b border-ink-800 text-xs text-ink-400 flex items-center justify-between">
          <div>
            <span className="text-ink-100 font-medium">{session.repo_summary.name}</span>
            {session.repo_summary.detected_stack.length > 0 && (
              <span className="ml-2">
                · {session.repo_summary.detected_stack.join(" · ")}
              </span>
            )}
            <span className="ml-2">· {session.repo_summary.total_files} files</span>
          </div>
        </div>

        <div
          ref={scrollerRef}
          className="flex-1 overflow-y-auto scrollbar-thin px-6 py-4 space-y-4"
        >
          {messages.length === 0 && !live && (
            <div className="text-sm text-ink-400 max-w-2xl">
              Start by asking something open-ended like "walk me through what
              this service does" or specific like "how does auth work, and
              what would you change about it?".
            </div>
          )}
          {messages.map((m) => (
            <Message key={m.id} message={m} onOpenCitation={openCitation} />
          ))}

          {live && (
            <LiveProgress
              phase={phase}
              steps={steps}
              toolBudget={toolBudget}
              rateLimit={rateLimit}
              partialAnswer={partialAnswer}
            />
          )}

          {error && (
            <div className="rounded border border-red-900 bg-red-950/40 p-3 text-sm text-red-200">
              {error}
            </div>
          )}
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
          className="border-t border-ink-800 px-6 py-3 flex gap-2"
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={busy ? "investigator is working…" : "ask the repo a question"}
            disabled={busy}
            className="flex-1 bg-ink-800 border border-ink-600 rounded-md px-3 py-2 text-sm placeholder:text-ink-400 focus:outline-none focus:border-indigo-500"
          />
          <button
            type="submit"
            disabled={busy || !input.trim()}
            className="bg-indigo-500 hover:bg-indigo-400 disabled:bg-ink-600 disabled:cursor-not-allowed text-white text-sm font-medium px-4 rounded-md transition"
          >
            Send
          </button>
        </form>
      </div>

      <aside className="w-[480px] flex-shrink-0 bg-ink-900/40">
        {viewer ? (
          <CitationViewer
            sessionId={session.session_id}
            citation={viewer}
            onClose={() => setViewer(null)}
          />
        ) : (
          <div className="h-full flex items-center justify-center text-xs text-ink-400 px-6 text-center">
            Click any citation pill to preview the source here.
          </div>
        )}
      </aside>
    </div>
  );
}
