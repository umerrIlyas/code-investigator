import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Citation, Message as MessageType } from "../api";
import AuditPanel from "./AuditPanel";
import { remarkCitations } from "./remarkCitations";

interface Props {
  message: MessageType;
  onOpenCitation: (c: Citation) => void;
}

// Parse a "path:start[-end]" label produced by the remark plugin.
const CITE_LABEL_RE = /^([\w./\-]+):(\d+)(?:-(\d+))?$/;

export default function Message({ message, onOpenCitation }: Props) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-2xl bg-indigo-500/15 border border-indigo-500/40 rounded-lg px-4 py-2 text-sm text-ink-100 whitespace-pre-wrap">
          {message.content}
        </div>
      </div>
    );
  }

  return (
    <div className="rounded-lg border border-ink-800 bg-ink-800/40">
      <div className="px-4 py-3 text-sm text-ink-100">
        <ReactMarkdown
          remarkPlugins={[remarkGfm, remarkCitations]}
          components={markdownComponents(onOpenCitation)}
        >
          {message.content}
        </ReactMarkdown>
      </div>
      {message.audit && (
        <AuditPanel audit={message.audit} onOpenCitation={onOpenCitation} />
      )}
    </div>
  );
}

function markdownComponents(
  onOpenCitation: (c: Citation) => void
): Components {
  return {
    // Citations are markdown links with href="cite:<label>". Anything else
    // we render as a plain external link.
    a({ href, children, ...rest }) {
      if (href?.startsWith("cite:")) {
        const label = href.slice("cite:".length);
        const m = CITE_LABEL_RE.exec(label);
        if (m) {
          const path = m[1];
          const start = parseInt(m[2], 10);
          const end = m[3] ? parseInt(m[3], 10) : undefined;
          return (
            <button
              type="button"
              onClick={() =>
                onOpenCitation({
                  path,
                  line_start: start,
                  line_end: end ?? null,
                })
              }
              className="inline-flex items-baseline mx-0.5 px-1.5 py-0.5 rounded bg-indigo-500/15 border border-indigo-500/30 text-indigo-300 font-mono text-[11px] hover:bg-indigo-500/25 leading-none align-baseline"
              title="open in viewer"
            >
              {label}
            </button>
          );
        }
      }
      return (
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="text-indigo-300 underline underline-offset-2 hover:text-indigo-200"
          {...rest}
        >
          {children}
        </a>
      );
    },
    h1: ({ children }) => (
      <h1 className="text-base font-semibold text-ink-100 mt-3 first:mt-0 mb-2">
        {children}
      </h1>
    ),
    h2: ({ children }) => (
      <h2 className="text-sm font-semibold text-ink-100 mt-3 first:mt-0 mb-1.5">
        {children}
      </h2>
    ),
    h3: ({ children }) => (
      <h3 className="text-sm font-medium text-ink-100 mt-2 first:mt-0 mb-1">
        {children}
      </h3>
    ),
    h4: ({ children }) => (
      <h4 className="text-xs font-medium uppercase tracking-wide text-ink-400 mt-2 first:mt-0 mb-1">
        {children}
      </h4>
    ),
    p: ({ children }) => (
      <p className="leading-relaxed mb-2 last:mb-0">{children}</p>
    ),
    ul: ({ children }) => (
      <ul className="list-disc pl-5 mb-2 last:mb-0 space-y-1">{children}</ul>
    ),
    ol: ({ children }) => (
      <ol className="list-decimal pl-5 mb-2 last:mb-0 space-y-1">{children}</ol>
    ),
    li: ({ children }) => <li className="leading-relaxed">{children}</li>,
    strong: ({ children }) => (
      <strong className="font-semibold text-ink-100">{children}</strong>
    ),
    em: ({ children }) => <em className="italic">{children}</em>,
    hr: () => <hr className="my-3 border-ink-700" />,
    blockquote: ({ children }) => (
      <blockquote className="border-l-2 border-ink-600 pl-3 text-ink-400 italic my-2">
        {children}
      </blockquote>
    ),
    code({ inline, children, ...rest }: any) {
      if (inline) {
        return (
          <code
            className="px-1 py-0.5 rounded bg-ink-900/70 border border-ink-700 text-[12px] font-mono text-ink-100"
            {...rest}
          >
            {children}
          </code>
        );
      }
      return (
        <code className="font-mono text-[12px]" {...rest}>
          {children}
        </code>
      );
    },
    pre: ({ children }) => (
      <pre className="my-2 p-3 rounded bg-ink-900/80 border border-ink-700 overflow-x-auto text-[12px] leading-5 scrollbar-thin">
        {children}
      </pre>
    ),
    table: ({ children }) => (
      <div className="my-2 overflow-x-auto scrollbar-thin">
        <table className="text-xs border-collapse w-full">{children}</table>
      </div>
    ),
    thead: ({ children }) => (
      <thead className="bg-ink-900/60">{children}</thead>
    ),
    th: ({ children }) => (
      <th className="border border-ink-700 px-2 py-1 text-left font-semibold text-ink-100">
        {children}
      </th>
    ),
    td: ({ children }) => (
      <td className="border border-ink-700 px-2 py-1 align-top">{children}</td>
    ),
  };
}
