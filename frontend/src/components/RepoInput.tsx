import { useState } from "react";
import { createSession, CreateSessionResponse } from "../api";

interface Props {
  onReady: (session: CreateSessionResponse, repoUrl: string) => void;
  initialError?: string | null;
}

export default function RepoInput({ onReady, initialError }: Props) {
  const [url, setUrl] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(initialError ?? null);

  async function submit() {
    if (!url.trim() || loading) return;
    setLoading(true);
    setError(null);
    const repoUrl = url.trim();
    try {
      const res = await createSession(repoUrl);
      onReady(res, repoUrl);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to start session");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="h-full flex items-center justify-center px-6">
      <div className="w-full max-w-xl">
        <h2 className="text-2xl font-semibold text-ink-100 mb-2">
          Investigate a repository
        </h2>
        <p className="text-sm text-ink-400 mb-6">
          Paste a public GitHub URL. We'll clone it (shallow, read-only) and
          you can start asking questions.
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
          className="space-y-3"
        >
          <input
            type="url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://github.com/owner/repo"
            disabled={loading}
            className="w-full bg-ink-800 border border-ink-600 rounded-md px-3 py-2 text-sm font-mono placeholder:text-ink-400 focus:outline-none focus:border-indigo-500"
          />
          <button
            type="submit"
            disabled={loading || !url.trim()}
            className="w-full bg-indigo-500 hover:bg-indigo-400 disabled:bg-ink-600 disabled:cursor-not-allowed text-white font-medium rounded-md py-2 text-sm transition"
          >
            {loading ? "Cloning + indexing…" : "Start session"}
          </button>
        </form>
        {error && (
          <div className="mt-4 p-3 bg-red-950/50 border border-red-900 rounded text-sm text-red-200">
            {error}
          </div>
        )}
        <div className="mt-8 text-xs text-ink-400 space-y-1">
          <div>Try:</div>
          <div className="font-mono">
            https://github.com/tiangolo/fastapi
          </div>
          <div className="font-mono">
            https://github.com/pallets/flask
          </div>
        </div>
      </div>
    </div>
  );
}
