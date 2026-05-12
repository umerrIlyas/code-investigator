# Codebase Investigator

Paste a public GitHub URL, ask questions about the code in plain English, and the agent investigates against the actual files and produces answers grounded in specific file/line citations. **Every non-trivial answer ships with its own audit** — an independent reviewer's take on whether the answer is worth trusting.

The audit is built two ways:

1. **Programmatic citation verification** (deterministic). Every `[path:line]` in the answer is parsed and checked against the cloned repo — does the file exist, is the line range within the file, and if a snippet was quoted, does it actually appear there. This catches the most common failure mode (hallucinated citations) cheaply and without a second LLM call.
2. **Separate-context Haiku critic**. A fresh `messages.create` call with a different model (Claude Haiku 4.5) reviews the investigator's final answer. It does **not** see the investigator's reasoning or tool transcript — only the question, the final answer, the prior-answers ledger, and the same read-only repo tools. Independence is the whole point: a same-prompt self-score doesn't catch reasoning gaps; a cold reviewer often does.

Both signals flow into a per-message badge (ok / warn / fail) and an expandable audit panel under each assistant message.

The conversation stays coherent across many turns via a **claims ledger** — a compact, citation-tagged summary of the agent's prior answers that is fed back into both the investigator (so it doesn't quietly contradict itself) and the critic (so contradictions are surfaced). When the ledger grows past 30 entries the oldest half is compressed with a Haiku call.

## Architecture at a glance

```
┌──────────────────────────────────────────────────────────────────────┐
│  Frontend (Vite + React + Tailwind)                                  │
│  RepoInput → ChatView → Message → AuditPanel → CitationViewer        │
│                  │ SSE                                                │
└──────────────────┼───────────────────────────────────────────────────┘
                   │
┌──────────────────▼───────────────────────────────────────────────────┐
│  FastAPI backend                                                     │
│                                                                      │
│  POST /api/session         clone --depth 1 → build index → summary   │
│  POST /api/session/{id}/message (SSE):                               │
│      → run_investigator()  Sonnet 4.6, tool-use loop, max 20 calls   │
│      → verify_all()        deterministic citation check              │
│      → run_audit()         Haiku 4.5, fresh context, separate prompt │
│      → append to transcript + ledger                                 │
│                                                                      │
│  Tools (shared by investigator & critic):                            │
│      repo_overview · list_dir · read_file · grep · find_files        │
└──────────────────────────────────────────────────────────────────────┘
```

## What's in each file

- [backend/app/main.py](backend/app/main.py) — FastAPI routes, SSE streaming.
- [backend/app/investigator.py](backend/app/investigator.py) — investigator tool-use loop (Sonnet 4.6).
- [backend/app/critic.py](backend/app/critic.py) — programmatic + LLM audit pipeline.
- [backend/app/citations.py](backend/app/citations.py) — citation parser + deterministic verifier.
- [backend/app/tools.py](backend/app/tools.py) — Claude tool schemas + dispatcher.
- [backend/app/prompts.py](backend/app/prompts.py) — investigator + critic system prompts and the critic rubric.
- [backend/app/sessions.py](backend/app/sessions.py) — in-memory session store + claims-ledger compression.
- [backend/app/repo.py](backend/app/repo.py) — clone, index, path-sandboxed file/grep tools.
- [frontend/src/components/](frontend/src/components/) — chat, message, audit panel, citation viewer.

## Running locally

Prereqs: Python 3.11+, Node 18+, `git`, an `ANTHROPIC_API_KEY`.

### Backend

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env       # then put your real key in .env
.venv/bin/uvicorn app.main:app --reload
```

The server boots on `http://127.0.0.1:8000`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

The UI opens on `http://localhost:5173`. Vite proxies `/api` to the backend.

### Backend tests

```bash
cd backend
.venv/bin/pytest -q
```

27 tests covering the citation parser, verifier, repo index, path sandboxing, and ledger summary logic.

## Trying it out

1. Open `http://localhost:5173`.
2. Paste a public GitHub URL (e.g. `https://github.com/pallets/flask`). The repo clones shallowly and the UI shows you the file count, languages, and detected stack.
3. Ask a question. You'll see the investigator's tool calls stream in real time, then its answer with clickable `[file:lines]` citation pills, then the audit badge resolves.
4. Click a citation pill to open the source in the right rail — the cited lines are highlighted in indigo.
5. Click the audit row under any answer to expand the per-citation check results and the Haiku critic's notes.

### Suggested first questions

- "How does auth work here, and what would you change about it?"
- "This signup flow feels off — walk me through it and flag anything risky."
- "Is there dead code? What's safe to delete?"
- "Why is this function async? Does it need to be?"
- "Suggest a better way to handle errors in the API layer."
- "Walk me through what this service does. Skip the obvious."

### Testing that the audit really catches things

Two easy ways to convince yourself the audit isn't decorative:

- **Hallucination injection.** In [backend/app/investigator.py](backend/app/investigator.py), append a bogus `[nonexistent/file.py:999]` to `final_text` before yielding the answer event. You should see the badge go red and a `hallucinated_citation` note appear, with the deterministic check reporting "path not in repo".
- **Contradiction probe.** Ask the same question two different ways across 4–5 turns, nudging the agent toward conflicting positions. The critic, which sees the claims ledger but not the investigator's reasoning, should emit a `contradicts_prior` note when a turn conflicts with an earlier one.

## Design notes

**Why a separate-context critic instead of self-scoring.** Asking a model to grade its own answer in the same prompt produces calibration theater — a confidence number that correlates more with how confident the answer *sounds* than with whether it's correct. The audit only matters if it can disagree with the investigator. We get that by (a) using a different model family, (b) giving the critic only the question and the final answer (no chain of thought), and (c) backing it with deterministic citation checks the LLM can't fudge.

**Why programmatic + LLM rather than one or the other.** Programmatic catches the cheap, high-frequency failure (made-up citations) for free. The LLM catches the things you can't pattern-match — reasoning gaps, overconfidence, suggestions that would break unrelated code, contradictions with earlier turns. They're complementary, and the worst-of-both severities is what drives the badge.

**Why a claims ledger.** Dumping the full transcript into every turn works for a few rounds and then your context cost and recency-bias both spike. The ledger keeps the spine of the conversation accessible (`T7: said auth uses session cookies, cited middleware/auth.py:42-90`) cheaply and lets us check coherence without re-reading every previous turn.

**Why no embeddings.** Citation-grounded retrieval on a single repo at this scope is well-served by regex + filename glob. An embedding index buys little for fact-finding questions and adds startup cost.

**Out of scope.** Multi-user auth, private repos, persistence across restarts, advanced UI (file tree, syntax highlighting in the viewer). Could be added; assessment chose breadth over polish.

## Deploying on Railway

Deploy as a single Docker image. The included [Dockerfile](Dockerfile) builds the frontend, copies the dist into the Python runtime, and FastAPI serves both the API and the static SPA. One service, one URL.

### Steps

1. **Push the repo to GitHub** (Railway pulls from there).
2. **New Project → Deploy from GitHub repo** in the Railway dashboard. Pick this repo.
3. Railway will detect the `Dockerfile` automatically. If it picks Nixpacks instead, switch the builder to **Dockerfile** under Service → Settings → Build.
4. **Add environment variables** under Service → Variables:
   - `ANTHROPIC_API_KEY` — required
   - `INVESTIGATOR_MODEL` — optional override (default `claude-sonnet-4-6`)
   - `CRITIC_MODEL` — optional override (default `claude-haiku-4-5-20251001`)
5. **Generate a domain** under Service → Settings → Networking → Generate Domain. Railway sets `PORT` automatically; the Dockerfile already binds to `0.0.0.0:$PORT`.
6. Trigger a deploy. First build is ~2–3 minutes (npm + pip).

### Verifying

- `https://<your-domain>/api/health` should return `{"ok":true}`.
- The root URL serves the SPA.
- Logs (Service → Deployments → View Logs) should show uvicorn started and no `ANTHROPIC_API_KEY not set` warning.

### Notes

- **Ephemeral disk.** Cloned repos live in `/tmp/cbi/...` and are wiped between deploys. Sessions don't persist across restarts (in-memory by design); the frontend's localStorage auto-recreates a fresh session against the same repo URL after a restart.
- **Resource sizing.** The default Railway starter is fine for demo use. Cloning a large repo (>200MB) plus the model's tool calls can spike memory briefly; if you bump into OOMs, raise the service's memory limit.
- **Cold start.** First request after an idle period clones nothing and hits `/api/health` quickly; the actual cold start is dominated by Docker container boot (~5s on Railway).
- **Custom domain.** Add it under Service → Settings → Networking → Custom Domain. CORS isn't an issue because the API and UI share the origin.

### Other platforms

The Dockerfile is platform-agnostic. Fly.io: `fly launch --copy-config --dockerfile Dockerfile`. Google Cloud Run: `gcloud run deploy --source .`. Render: pick "Web Service" with the Dockerfile. Same env vars apply.

