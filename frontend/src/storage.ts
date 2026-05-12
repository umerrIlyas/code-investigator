// LocalStorage shim for the currently-open session.
//
// Backend sessions live in process memory and disappear on restart, so the
// pair (session_id, repo_url) is the smallest thing we can persist that
// lets us either (a) keep going with the same backend session or (b)
// auto-recreate the session against the same repo if the backend lost it.
//
// Conversation history is reloaded from the backend via GET /api/session/{id}.
// We do NOT cache messages locally — if the backend lost the session, the
// history is gone regardless, and stale local messages would be misleading.

import type { CreateSessionResponse, RepoSummary } from "./api";

const KEY = "cbi.session.v1";

export interface StoredSession {
  session_id: string;
  repo_url: string;
  repo_summary: RepoSummary;
}

export function saveSession(s: CreateSessionResponse, repoUrl: string): void {
  try {
    const stored: StoredSession = {
      session_id: s.session_id,
      repo_url: repoUrl,
      repo_summary: s.repo_summary,
    };
    localStorage.setItem(KEY, JSON.stringify(stored));
  } catch {
    // Storage may be unavailable (private mode, quota). Silent fail —
    // session simply won't persist across refresh.
  }
}

export function loadSession(): StoredSession | null {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    // Defensive shape check; old stored versions get dropped on the floor.
    if (
      typeof parsed?.session_id === "string" &&
      typeof parsed?.repo_url === "string" &&
      typeof parsed?.repo_summary?.name === "string"
    ) {
      return parsed as StoredSession;
    }
    return null;
  } catch {
    return null;
  }
}

export function clearSession(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    /* ignore */
  }
}
