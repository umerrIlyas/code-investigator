// Thin API client + SSE consumer for the investigator backend.
//
// The backend streams a sequence of named events per turn:
//   status        | freeform progress
//   tool_use      | { name, input }
//   tool_result   | { name, preview }
//   answer        | { text, citations, tool_calls_used }
//   audit         | { message_id, audit, tool_calls }
//   done          | { message_id }
//   error         | { message }
// The component using sendMessage gets one callback per event.

export type Severity = "ok" | "warn" | "fail";

export interface Citation {
  path: string;
  line_start: number;
  line_end?: number | null;
  snippet?: string | null;
}

export interface CitationCheck {
  citation: Citation;
  file_exists: boolean;
  line_range_valid: boolean;
  snippet_matches?: boolean | null;
  note?: string | null;
}

export interface CriticNote {
  kind: string;
  description: string;
  severity: Severity;
  related_citations: Citation[];
}

export interface Audit {
  citation_checks: CitationCheck[];
  critic_notes: CriticNote[];
  severity: Severity;
  critic_summary?: string | null;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  audit?: Audit | null;
  ts: string;
}

export interface RepoSummary {
  name: string;
  total_files: number;
  languages: Record<string, number>;
  readme_excerpt?: string | null;
  top_level: string[];
  detected_stack: string[];
}

export interface CreateSessionResponse {
  session_id: string;
  repo_summary: RepoSummary;
}

export interface SessionView {
  session_id: string;
  repo_url: string;
  repo_summary: RepoSummary;
  messages: Message[];
}

export async function createSession(repoUrl: string): Promise<CreateSessionResponse> {
  const res = await fetch("/api/session", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ repo_url: repoUrl }),
  });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return res.json();
}

export async function getSession(id: string): Promise<SessionView> {
  const res = await fetch(`/api/session/${id}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export interface FileSlice {
  path: string;
  start: number;
  end: number;
  total_lines: number;
  content: string;
  truncated: boolean;
}

export async function getFile(
  sessionId: string,
  path: string,
  start?: number,
  end?: number
): Promise<FileSlice> {
  const params = new URLSearchParams({ path });
  if (start) params.set("start", String(start));
  if (end) params.set("end", String(end));
  const res = await fetch(`/api/session/${sessionId}/file?${params}`);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export type StreamEvent =
  | { kind: "user_message"; data: { id: string; content: string } }
  | { kind: "status"; data: { message: string } }
  | { kind: "phase"; data: { phase: "investigating" | "auditing" } }
  | {
      kind: "tool_use";
      data: {
        name: string;
        input: Record<string, unknown>;
        tool_use_id?: string;
        tool_calls_used?: number;
        tool_calls_budget?: number;
      };
    }
  | {
      kind: "tool_result";
      data: { name: string; tool_use_id?: string; preview: string };
    }
  | {
      kind: "audit_tool_use";
      data: { name: string; input: Record<string, unknown> };
    }
  | {
      kind: "rate_limit";
      data: { delay: number; attempt: number; reason: string; phase?: string };
    }
  | { kind: "answer"; data: { text: string; citations: Citation[]; tool_calls_used: number } }
  | { kind: "audit"; data: { message_id: string; audit: Audit; tool_calls: number } }
  | { kind: "done"; data: { message_id: string } }
  | { kind: "error"; data: { message: string } };

export async function sendMessage(
  sessionId: string,
  content: string,
  onEvent: (e: StreamEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`/api/session/${sessionId}/message`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ content }),
    signal,
  });
  if (!res.ok || !res.body) {
    throw new Error((await res.text()) || `HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const chunk = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      const event = parseSseChunk(chunk);
      if (event) onEvent(event);
    }
  }
}

function parseSseChunk(chunk: string): StreamEvent | null {
  let event = "message";
  let data = "";
  for (const line of chunk.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!data) return null;
  try {
    return { kind: event as StreamEvent["kind"], data: JSON.parse(data) } as StreamEvent;
  } catch {
    return null;
  }
}
