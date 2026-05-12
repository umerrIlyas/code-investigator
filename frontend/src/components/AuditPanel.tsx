import { useState } from "react";
import { Audit, Citation, Severity } from "../api";

interface Props {
  audit: Audit;
  onOpenCitation: (c: Citation) => void;
}

const SEV_COLORS: Record<Severity, string> = {
  ok: "bg-emerald-500",
  warn: "bg-amber-400",
  fail: "bg-red-500",
};

const SEV_LABELS: Record<Severity, string> = {
  ok: "Audit passed",
  warn: "Audit flags",
  fail: "Audit failed",
};

const KIND_LABELS: Record<string, string> = {
  hallucinated_citation: "Hallucinated citation",
  reasoning_gap: "Reasoning gap",
  overconfident: "Overconfidence",
  contradicts_prior: "Contradicts earlier answer",
  unsafe_suggestion: "Unsafe suggestion",
  missing_evidence: "Missing evidence",
  ok: "OK",
};

export default function AuditPanel({ audit, onOpenCitation }: Props) {
  const [open, setOpen] = useState(audit.severity !== "ok");

  const failedChecks = audit.citation_checks.filter(
    (c) => !c.file_exists || !c.line_range_valid || c.snippet_matches === false
  );
  const passedChecks = audit.citation_checks.length - failedChecks.length;

  return (
    <div className="border-t border-ink-800">
      <button
        onClick={() => setOpen((o) => !o)}
        className="w-full flex items-center gap-2 px-4 py-2 text-left hover:bg-ink-800/60 transition"
      >
        <span className={`inline-block h-2 w-2 rounded-full ${SEV_COLORS[audit.severity]}`} />
        <span className="text-xs font-medium text-ink-100">
          {SEV_LABELS[audit.severity]}
        </span>
        <span className="text-xs text-ink-400">
          {passedChecks}/{audit.citation_checks.length} citations verified
          {audit.critic_notes.length > 0 &&
            ` · ${audit.critic_notes.filter((n) => n.kind !== "ok").length} critic note(s)`}
        </span>
        <span className="ml-auto text-xs text-ink-400">{open ? "−" : "+"}</span>
      </button>

      {open && (
        <div className="px-4 pb-3 space-y-3 text-xs">
          {audit.critic_summary && (
            <div className="italic text-ink-400 border-l border-ink-600 pl-3">
              {audit.critic_summary}
            </div>
          )}

          {audit.citation_checks.length > 0 && (
            <div>
              <div className="text-[10px] uppercase tracking-wide text-ink-400 mb-1">
                Citation check
              </div>
              <ul className="space-y-1">
                {audit.citation_checks.map((c, i) => {
                  const sev = severityOf(c);
                  return (
                    <li key={i} className="flex items-baseline gap-2">
                      <span className={`inline-block h-1.5 w-1.5 rounded-full ${SEV_COLORS[sev]} translate-y-1`} />
                      <button
                        onClick={() => onOpenCitation(c.citation)}
                        className="font-mono text-indigo-300 hover:underline"
                      >
                        {labelOf(c.citation)}
                      </button>
                      {c.note && <span className="text-ink-400">— {c.note}</span>}
                      {!c.note && c.snippet_matches && (
                        <span className="text-emerald-400">— snippet match</span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}

          {audit.critic_notes.length > 0 && (
            <div>
              <div className="text-[10px] uppercase tracking-wide text-ink-400 mb-1">
                Critic notes (Haiku 4.5, separate context)
              </div>
              <ul className="space-y-1.5">
                {audit.critic_notes.map((n, i) => (
                  <li key={i} className="flex items-start gap-2">
                    <span className={`inline-block h-1.5 w-1.5 rounded-full ${SEV_COLORS[n.severity]} translate-y-1.5`} />
                    <div>
                      <span className="font-medium text-ink-100">
                        {KIND_LABELS[n.kind] ?? n.kind}
                      </span>
                      <span className="text-ink-400"> — {n.description}</span>
                      {n.related_citations.length > 0 && (
                        <div className="mt-0.5 flex flex-wrap gap-1">
                          {n.related_citations.map((c, j) => (
                            <button
                              key={j}
                              onClick={() => onOpenCitation(c)}
                              className="font-mono text-[11px] text-indigo-300 hover:underline"
                            >
                              {labelOf(c)}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function severityOf(check: Audit["citation_checks"][number]): Severity {
  if (!check.file_exists || !check.line_range_valid) return "fail";
  if (check.snippet_matches === false) return "warn";
  return "ok";
}

function labelOf(c: Citation): string {
  if (c.line_end && c.line_end !== c.line_start) {
    return `${c.path}:${c.line_start}-${c.line_end}`;
  }
  return `${c.path}:${c.line_start}`;
}
