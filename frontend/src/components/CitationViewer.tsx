import { useEffect, useState } from "react";
import { Citation, FileSlice, getFile } from "../api";

interface Props {
  sessionId: string;
  citation: Citation;
  onClose: () => void;
}

export default function CitationViewer({ sessionId, citation, onClose }: Props) {
  const [slice, setSlice] = useState<FileSlice | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setSlice(null);
    // Show some context above/below the cited range.
    const pad = 6;
    const start = Math.max(1, citation.line_start - pad);
    const end = (citation.line_end ?? citation.line_start) + pad;
    getFile(sessionId, citation.path, start, end)
      .then((s) => {
        if (!cancelled) setSlice(s);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "failed");
      })
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [sessionId, citation.path, citation.line_start, citation.line_end]);

  const cStart = citation.line_start;
  const cEnd = citation.line_end ?? citation.line_start;

  return (
    <div className="h-full flex flex-col">
      <div className="px-4 py-3 border-b border-ink-800 flex items-center justify-between">
        <div className="min-w-0">
          <div className="text-xs text-ink-400">Citation viewer</div>
          <div className="font-mono text-sm text-ink-100 truncate">
            {citation.path}:{cStart}
            {cEnd !== cStart ? `-${cEnd}` : ""}
          </div>
        </div>
        <button
          onClick={onClose}
          className="text-xs text-ink-400 hover:text-ink-100"
        >
          close
        </button>
      </div>
      <div className="flex-1 overflow-y-auto scrollbar-thin font-mono text-[12px] leading-5">
        {loading && <div className="px-4 py-3 text-ink-400">loading…</div>}
        {error && (
          <div className="px-4 py-3 text-red-300">
            {error}
            <div className="text-ink-400 mt-1">
              This is the deterministic check failing — the path or range
              referenced doesn't exist in the cloned repo.
            </div>
          </div>
        )}
        {slice && (
          <pre className="px-4 py-3 whitespace-pre">
            {slice.content
              .split("\n")
              .map((line, i) => {
                // line already has "%5d  " prefix from the backend.
                const m = line.match(/^\s*(\d+) {2}/);
                const lineNo = m ? parseInt(m[1], 10) : -1;
                const inRange = lineNo >= cStart && lineNo <= cEnd;
                return (
                  <span
                    key={i}
                    className={
                      inRange
                        ? "block bg-indigo-500/15 text-ink-100"
                        : "block text-ink-400"
                    }
                  >
                    {line}
                  </span>
                );
              })}
          </pre>
        )}
      </div>
    </div>
  );
}
