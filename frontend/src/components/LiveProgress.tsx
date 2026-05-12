// Renders what the investigator/critic is doing right now.
//
// Three blocks:
//   - Phase chip: "Investigating" or "Auditing" with a spinner
//   - Active step: most recent tool call, rendered prominently
//   - History rail: prior completed steps, dimmed
//   - Rate-limit banner: shown over the top when we're throttled, with a
//     live countdown so the user knows pauses are external, not bugs
//
// Steps are matched by tool_use_id so the same id flips from "in flight" to
// "done" when the result arrives.

import { useEffect, useState } from "react";
import { ToolCategory } from "./ToolLabel";

export type Phase = "investigating" | "auditing" | null;

export interface Step {
  key: string;
  verb: string;
  target: string;
  category: ToolCategory;
  source: "investigator" | "critic";
  done: boolean;
  resultPreview?: string;
}

export interface RateLimit {
  delay: number; // seconds
  reason: string;
  attempt: number;
  startedAt: number; // Date.now()
}

interface Props {
  phase: Phase;
  steps: Step[];
  toolBudget?: { used: number; total: number } | null;
  rateLimit: RateLimit | null;
  partialAnswer: string | null;
}

const CATEGORY_COLOR: Record<ToolCategory, string> = {
  explore: "text-sky-300",
  read: "text-emerald-300",
  search: "text-amber-300",
  overview: "text-violet-300",
};

export default function LiveProgress({
  phase,
  steps,
  toolBudget,
  rateLimit,
  partialAnswer,
}: Props) {
  // Active step is the latest not-yet-done step; if all done, it's the last.
  const inFlight = [...steps].reverse().find((s) => !s.done);
  const active = inFlight ?? steps[steps.length - 1];
  const history = steps.filter((s) => s.key !== active?.key);

  return (
    <div className="rounded-lg border border-ink-600 bg-ink-800/40 p-4 space-y-3 relative overflow-hidden">
      <div className="flex items-center gap-2">
        <PhaseChip phase={phase} />
        {toolBudget && (
          <span className="ml-auto text-[10px] uppercase tracking-wide text-ink-400">
            {toolBudget.used}/{toolBudget.total} tool calls
          </span>
        )}
      </div>

      {rateLimit && <RateLimitBanner rl={rateLimit} />}

      {active ? (
        <div className="flex items-baseline gap-2">
          {!active.done ? (
            <Spinner />
          ) : (
            <span className="inline-block w-3 h-3 rounded-full bg-emerald-400/70" />
          )}
          <div className="text-sm">
            <span className={`font-medium ${CATEGORY_COLOR[active.category]}`}>
              {active.verb}
            </span>
            {active.target && (
              <span className="ml-1.5 font-mono text-ink-100">{active.target}</span>
            )}
            {active.source === "critic" && (
              <span className="ml-2 text-[10px] uppercase tracking-wide text-amber-300/80">
                auditor
              </span>
            )}
          </div>
        </div>
      ) : (
        // No active step yet: render a prominent placeholder so the panel
        // never looks empty. Happens (a) right after Send before the first
        // tool_use, and (b) right after the answer before the critic emits.
        <ThinkingRow phase={phase} hasPartial={partialAnswer !== null} />
      )}

      {history.length > 0 && (
        <ul className="space-y-1 pl-5 text-xs text-ink-400">
          {history.slice(-6).map((s) => (
            <li key={s.key} className="flex items-baseline gap-2">
              <span className="inline-block w-1.5 h-1.5 rounded-full bg-ink-600 translate-y-1" />
              <span className={CATEGORY_COLOR[s.category]}>{s.verb}</span>
              {s.target && <span className="font-mono text-ink-400">{s.target}</span>}
            </li>
          ))}
        </ul>
      )}

      {partialAnswer !== null && (
        <div className="pt-2 border-t border-ink-700 text-sm text-ink-100 whitespace-pre-wrap">
          {partialAnswer}
          <span className="ml-1 inline-block w-1.5 h-3 bg-ink-100 animate-pulse" />
        </div>
      )}

    </div>
  );
}

function ThinkingRow({
  phase,
  hasPartial,
}: {
  phase: Phase;
  hasPartial: boolean;
}) {
  // After the answer arrives but before the audit emits, partialAnswer is
  // already shown; here we just say what the auditor is doing.
  let label = "Working on it…";
  let detail = "the model is preparing its response";
  if (phase === "investigating") {
    label = "Thinking about your question…";
    detail = "deciding which files to open";
  } else if (phase === "auditing") {
    label = hasPartial ? "Reviewing the answer…" : "Preparing audit…";
    detail = "independent reviewer (Haiku 4.5, separate context)";
  }
  return (
    <div className="flex items-baseline gap-2">
      <Spinner />
      <div className="text-sm">
        <span className="font-medium text-ink-100">{label}</span>
        <span className="ml-2 text-xs text-ink-400">{detail}</span>
      </div>
    </div>
  );
}

function PhaseChip({ phase }: { phase: Phase }) {
  if (!phase) return null;
  const isInvestigating = phase === "investigating";
  return (
    <div
      className={
        "inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-medium uppercase tracking-wide " +
        (isInvestigating
          ? "bg-indigo-500/20 text-indigo-200 border border-indigo-500/40"
          : "bg-amber-500/20 text-amber-200 border border-amber-500/40")
      }
    >
      <Spinner small />
      {isInvestigating ? "Investigating" : "Auditing"}
    </div>
  );
}

function Spinner({ small }: { small?: boolean }) {
  const cls = small ? "h-2.5 w-2.5" : "h-3 w-3";
  return (
    <span
      className={`inline-block ${cls} rounded-full border-2 border-current border-r-transparent animate-spin`}
      aria-label="working"
    />
  );
}

function RateLimitBanner({ rl }: { rl: RateLimit }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(id);
  }, []);
  const elapsed = (now - rl.startedAt) / 1000;
  const remaining = Math.max(0, Math.ceil(rl.delay - elapsed));
  return (
    <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200 flex items-center gap-2">
      <span className="inline-block h-2 w-2 rounded-full bg-amber-400 animate-pulse" />
      <span className="font-medium">{rl.reason}</span>
      <span className="text-amber-300/90">
        — retrying in <span className="font-mono">{remaining}s</span> (attempt {rl.attempt})
      </span>
    </div>
  );
}
