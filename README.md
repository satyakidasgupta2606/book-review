# Book Review Analysis — React + FastAPI

Same five screens as the Streamlit app (Auth, Query Reviews RAG, Query Reviews
Direct, Word Cloud, Embed/Manage), same saffron/navy visual theme, same
underlying logic (embedding, chunking, rate-limiting/retry, resumable
checkpoints, RAG batching, PDF export). The framework changed; the product
didn't.

## Why this isn't a 1:1 mechanical port

Streamlit's whole model works because the app is one long-lived Python
script per browser tab — a slow embed job just blocks that script and
updates a placeholder in place. A stateless HTTP API can't do that: a
multi-minute embed run (rate-limited to ~66 req/min, easily hundreds of
chunks for a real book) can't sit inside a single request. So:

- **Embedding and both query modes run as background jobs.** `POST
  /books/embed`, `POST /query/rag`, `POST /query/direct` all return
  immediately with a `job_id`; the frontend polls `GET /jobs/{id}` every
  ~1.2s and renders whatever progress is reported (`app/jobs.py`).
- **Auth is now a Bearer JWT**, not Streamlit's built-in per-tab
  `session_state`. Every request carries `Authorization: Bearer <token>`.

## Layout

```
backend/            FastAPI app
  app/
    core/            ported business logic (embedder, query engine, pdf export,
                      wordcloud, token tracker, firebase client, auth service) —
                      same logic as the Streamlit app's source/ modules, with
                      st.cache_resource/st.session_state replaced by plain
                      lru_cache / module-level dicts
    routers/          auth, books, jobs, query, export, wordcloud, tokens
    jobs.py           in-memory background job store (see caveats below)
    deps.py           JWT auth dependency
    config.py         ported constants.py
  requirements.txt
  .env.example

frontend/            Vite + React (plain JS, no TS/UI framework — matches
                     the original app's minimal-dependency footprint)
  src/
    api/client.js     fetch wrapper + job-polling helper
    context/          auth state
    components/        Sidebar, BookPicker, AnswerBlocks
    pages/             AuthPage, QueryRagPage, QueryDirectPage, WordCloudPage,
                       EmbedManagePage
    styles/theme.css   ported palette/typography; Streamlit's [data-testid]
                       selectors replaced with plain element/class rules
  .env.example
```

## Running it locally

**Backend**
```bash
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in FIREBASE_WEB_API_KEY, GOOGLE_API_KEY, JWT_SECRET,
                       # RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET (see Webhook Setup
                       # below for RAZORPAY_WEBHOOK_SECRET)
# either set FIREBASE_CREDENTIALS_PATH or drop firebase_credentials.json in backend/
uvicorn app.main:app --reload --port 8001
```

**Frontend**
```bash
cd frontend
npm install
cp .env.example .env   # VITE_API_BASE=http://localhost:8001
npm run dev
```

Open `http://localhost:5175`.

## Webhook setup (Razorpay)

`POST /payments/webhook` (`app/routers/payments.py`) is a server-side backup
to the client-side payment flow. The normal path — Razorpay Checkout's
`handler` callback → `POST /payments/verify` — works, but relies on the
user's browser successfully reaching your server after payment. If the tab
closes, the network drops, or the browser crashes in that window, the
payment succeeds on Razorpay's side but your backend never finds out. The
webhook is Razorpay notifying your server directly, independent of the
client, which is what Razorpay's own best-practices docs and go-live
checklist call for.

Both paths call the same underlying `_credit_payment_for_order()`, guarded
by the same idempotency check (keyed on `razorpay_order_id`) already used
for the client flow — whichever arrives first credits the payment; the
other is a safe no-op, so there's no risk of double-crediting a user.

**Setup:**
1. Razorpay Dashboard → Account & Settings → Webhooks → **+ Add New Webhook**
2. Webhook URL: `https://<your-public-url>/payments/webhook`
3. Secret: any strong random string — **does not** need to match
   `RAZORPAY_KEY_SECRET` (Razorpay's own recommendation: keep them
   separate)
4. Active Events: **payment.captured** (that's the only event this endpoint
   currently acts on — anything else is acknowledged with `{"status":
   "ignored"}` so Razorpay doesn't retry it as a failed delivery)
5. Set `RAZORPAY_WEBHOOK_SECRET` in `backend/.env` to the exact secret from
   step 3, then restart uvicorn

**Local development** — Razorpay refuses `localhost` webhook URLs outright,
so you need a public tunnel pointing at your local backend:
```bash
ngrok http 8001
# or: cloudflared tunnel --url http://localhost:8001
```
Use the resulting public HTTPS URL + `/payments/webhook` as the Webhook URL
in step 2. Free-tier ngrok gives you a new random URL every restart — update
the Dashboard each time, or use a reserved domain (ngrok paid tier) to avoid
that.

## What's simplified here vs. a production rollout

These were called out in the earlier estimate as things that could move the
timeline — flagging exactly where they live in this code:

1. **Firebase ID token isn't re-verified server-side** on every request
   (`app/deps.py`, `app/core/auth_service.py` — both have `NOTE:` comments
   marking this). Right now a request is trusted if our own JWT is valid;
   add `firebase_admin.auth.verify_id_token(...)` in `get_current_user()`
   for real production auth hardening.
2. **In-memory job store and token tracker** (`app/jobs.py`,
   `app/core/token_tracker.py`) — fine for one process, lost on restart,
   and won't coordinate across multiple worker processes. Swap for
   Redis-backed state (or Celery/RQ for the jobs themselves) if you deploy
   with more than one worker.
3. **Progress is polling-based**, not WebSocket/SSE-driven. Simpler to
   build and debug; slightly less snappy than push-based progress. Easy to
   upgrade later since the frontend already isolates all job-progress logic
   behind `pollJob()` in `src/api/client.js`.
4. **`AuthContext` doesn't rehydrate the user on a hard refresh** — a
   stored token still authenticates API calls, but the UI drops back to the
   login screen until a `GET /auth/me` endpoint is added to look up who a
   token belongs to.
5. **CORS is wide open to `localhost:5175`** by env var — tighten
   `CORS_ORIGINS` before deploying anywhere real.

None of these block local development or a demo — they're the concrete
version of the "production hardening" line item from the earlier estimate.
