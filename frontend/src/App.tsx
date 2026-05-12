import { useEffect, useState } from "react";
import { createSession, CreateSessionResponse, getSession, Message } from "./api";
import RepoInput from "./components/RepoInput";
import ChatView from "./components/ChatView";
import { clearSession, loadSession, saveSession } from "./storage";

type RestoreState =
  | { kind: "checking" }
  | { kind: "ready" }
  | { kind: "rehydrating"; repoName: string };

export default function App() {
  const [session, setSession] = useState<CreateSessionResponse | null>(null);
  const [restoredMessages, setRestoredMessages] = useState<Message[]>([]);
  const [restore, setRestore] = useState<RestoreState>({ kind: "checking" });
  const [restoreError, setRestoreError] = useState<string | null>(null);

  // On mount, try to restore the last session from localStorage. If the
  // backend still has it → reuse the session_id + load transcript. If it
  // doesn't (backend restarted), silently recreate a fresh session against
  // the same repo URL so the user doesn't have to paste it again.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const stored = loadSession();
      if (!stored) {
        setRestore({ kind: "ready" });
        return;
      }
      setRestore({ kind: "rehydrating", repoName: stored.repo_summary.name });
      try {
        const view = await getSession(stored.session_id);
        if (cancelled) return;
        setSession({
          session_id: view.session_id,
          repo_summary: view.repo_summary,
        });
        setRestoredMessages(view.messages);
        setRestore({ kind: "ready" });
      } catch {
        // Backend forgot this session — usually a restart. Recreate
        // transparently using the stored repo URL.
        try {
          const fresh = await createSession(stored.repo_url);
          if (cancelled) return;
          saveSession(fresh, stored.repo_url);
          setSession(fresh);
          setRestoredMessages([]);
          setRestore({ kind: "ready" });
        } catch (e) {
          if (cancelled) return;
          clearSession();
          setRestoreError(
            e instanceof Error
              ? `Could not restore session: ${e.message}`
              : "Could not restore session"
          );
          setRestore({ kind: "ready" });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  function onSessionReady(s: CreateSessionResponse, repoUrl: string) {
    saveSession(s, repoUrl);
    setSession(s);
    setRestoredMessages([]);
  }

  function onNewSession() {
    clearSession();
    setSession(null);
    setRestoredMessages([]);
  }

  return (
    <div className="h-full flex flex-col">
      <header className="border-b border-ink-800 bg-ink-900/90 backdrop-blur px-6 py-3 flex items-center justify-between">
        <div>
          <h1 className="text-sm font-semibold tracking-tight text-ink-100">
            Codebase Investigator
          </h1>
          <p className="text-xs text-ink-400">
            Ask a public GitHub repo anything. Every answer is audited by an
            independent reviewer.
          </p>
        </div>
        {session && (
          <button
            onClick={onNewSession}
            className="text-xs text-ink-400 hover:text-ink-100 underline-offset-2 hover:underline"
          >
            new session
          </button>
        )}
      </header>

      <main className="flex-1 min-h-0">
        {restore.kind === "checking" && (
          <div className="h-full flex items-center justify-center text-sm text-ink-400">
            checking for a saved session…
          </div>
        )}
        {restore.kind === "rehydrating" && (
          <div className="h-full flex items-center justify-center text-sm text-ink-400">
            restoring session for <span className="font-mono ml-1">{restore.repoName}</span>…
          </div>
        )}
        {restore.kind === "ready" && !session && (
          <RepoInput onReady={onSessionReady} initialError={restoreError} />
        )}
        {restore.kind === "ready" && session && (
          <ChatView session={session} initialMessages={restoredMessages} />
        )}
      </main>
    </div>
  );
}
