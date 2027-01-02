import { pollDelay } from "../constants/polling";
const API_BASE = import.meta.env.VITE_API_BASE || "http://localhost:8001";

function getToken() {
  return localStorage.getItem("br_token");
}

async function request(path, { method = "GET", body, isForm = false } = {}) {
  const headers = {};
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (!isForm && body !== undefined) headers["Content-Type"] = "application/json";

  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    body: isForm ? body : body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (!res.ok) {
    let detail = res.statusText;
    let structuredDetail = null;
    try {
      const data = await res.json();
      if (Array.isArray(data.detail)) {
        // FastAPI's 422 validation-error shape: detail is a list of
        // {loc, msg, type} objects, not a string — passing that straight
        // into new Error() stringifies each object as "[object Object]"
        // instead of anything readable. Build a real message from it.
        detail = data.detail
          .map((e) => {
            const field = Array.isArray(e.loc) ? e.loc[e.loc.length - 1] : "";
            return field ? `${field}: ${e.msg}` : e.msg || JSON.stringify(e);
          })
          .join("; ");
      } else if (data.detail && typeof data.detail === "object") {
        // A structured error detail (e.g. chapter-name resolution errors
        // — {message, chapter_name, occurrences}), not FastAPI's default
        // string/array shapes. Same "[object Object]" risk as the array
        // case above if not handled explicitly. Use .message for the
        // human-readable string, but keep the full object attached to
        // the thrown Error so callers that need the extra detail
        // (e.g. AddBookPage showing occurrence context) can still get it.
        detail = data.detail.message || JSON.stringify(data.detail);
        structuredDetail = data.detail;
      } else if (data.detail) {
        detail = data.detail;
      }
    } catch {
      /* non-JSON error body */
    }
    const err = new Error(detail);
    if (structuredDetail) err.detail = structuredDetail;
    throw err;
  }

  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) return res.json();
  return res.blob();
}

export const api = {
  // ── Auth ──────────────────────────────────────────────────────────────
  signup: (email, password, profile) =>
    request("/auth/signup", { method: "POST", body: { email, password, ...profile } }),
  login: (email, password) =>
    request("/auth/login", { method: "POST", body: { email, password } }),
  getMe: () => request("/auth/me"),
  getProfile: () => request("/auth/profile"),
  updateProfile: (first_name, last_name, state, city, pin, gender) =>
    request("/auth/profile", {
      method: "PATCH",
      body: { first_name, last_name, state, city, pin, gender },
    }),

  // ── Books ─────────────────────────────────────────────────────────────
  listBooks: () => request("/books"),
  listIndexedBooks: () => request("/books/indexed"),
  searchBooks: (q = "", page = 1, pageSize = 50) =>
    request(`/books/search?q=${encodeURIComponent(q)}&page=${page}&page_size=${pageSize}`),
  // academic: {board, degree, stream} — names from Masters ("" clears one).
  updateBook: (fileName, title, author, date, comment, category, academic = {}) =>
    request(`/books/${encodeURIComponent(fileName)}`, { method: "PATCH", body: { title, author, date, comment, category, ...academic } }),
  listCategories: () => request("/categories"),
  // Masters > Thinking Levels — which thinking levels each chat model allows
  listThinkingLevels: () => request("/thinking-levels"),
  // levels: [{ name, value, order }]; parameter: "auto" | "thinking_level" | "reasoning_effort" | "thinking_budget" | ...
  saveThinkingLevels: (model_id, parameter, levels) =>
    request("/thinking-levels", { method: "PUT", body: { model_id, parameter, levels } }),
  deleteThinkingLevels: (model_id) =>
    request(`/thinking-levels?model_id=${encodeURIComponent(model_id)}`, { method: "DELETE" }),
  // Masters > Subject (stored as categories); stream_id: the Stream it belongs to.
  createCategory: (name, stream_id) => request("/categories", { method: "POST", body: { name, stream_id } }),
  renameCategory: (id, name, stream_id) =>
    request(`/categories/${encodeURIComponent(id)}`, { method: "PUT", body: { name, stream_id } }),
  deleteCategory: (id) => request(`/categories/${encodeURIComponent(id)}`, { method: "DELETE" }),
  // Masters > Board/University, Stream, Degree (kind: "boards" | "streams" | "degrees")
  listMaster: (kind) => request(`/masters/${kind}`),
  // Student menu (admin-only): q = search words, "" = every student (Show All)
  listStudents: (q = "") => request(`/students?${new URLSearchParams({ q })}`),
  createStudent: (student) => request("/students", { method: "POST", body: student }),
  updateStudent: (id, student) => request(`/students/${encodeURIComponent(id)}`, { method: "PUT", body: student }),
  deleteStudent: (id) => request(`/students/${encodeURIComponent(id)}`, { method: "DELETE" }),
  createMasterItem: (kind, name) => request(`/masters/${kind}`, { method: "POST", body: { name } }),
  renameMasterItem: (kind, id, name) =>
    request(`/masters/${kind}/${encodeURIComponent(id)}`, { method: "PUT", body: { name } }),
  deleteMasterItem: (kind, id) => request(`/masters/${kind}/${encodeURIComponent(id)}`, { method: "DELETE" }),
  updateChapters: (fileName, chapters) =>
    request(`/books/${encodeURIComponent(fileName)}/chapters`, { method: "PUT", body: { chapters } }),
  deleteBook: (fileName) =>
    request(`/books/${encodeURIComponent(fileName)}`, { method: "DELETE" }),
  uploadBooks: (files) => {
    const form = new FormData();
    for (const f of files) form.append("files", f);
    return request("/books/upload", { method: "POST", body: form, isForm: true });
  },
  analyzeFilePreupload: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("/books/analyze-file", { method: "POST", body: form, isForm: true });
  },
  bookChunkSettings: () => request("/books/chunk-settings"),
  readPagesPreupload: (file, model_id, confirm = false, thinking = "") => {
    const form = new FormData();
    form.append("file", file);
    form.append("model_id", model_id);
    form.append("confirm", confirm ? "true" : "false");
    if (thinking) form.append("thinking", thinking);
    return request("/books/read-pages-preupload", { method: "POST", body: form, isForm: true });
  },
  downloadCleanedPdf: (fileName) => request(`/books/${encodeURIComponent(fileName)}/cleaned-pdf`),
  addBook: (file, title, author, date, force = false, chunk_size = null, chunk_overlap = null, chunk_mode = "fixed", comment = "", chapters = [], category = "", academic = {}) => {
    const form = new FormData();
    form.append("file", file);
    form.append("title", title);
    form.append("author", author);
    form.append("date", date);
    form.append("comment", comment);
    form.append("category", category);
    form.append("board", academic.board || "");
    form.append("degree", academic.degree || "");
    form.append("stream", academic.stream || "");
    form.append("chapters", JSON.stringify(chapters));
    form.append("force", force);
    form.append("chunk_mode", chunk_mode);
    if (chunk_size != null) form.append("chunk_size", chunk_size);
    if (chunk_overlap != null) form.append("chunk_overlap", chunk_overlap);
    return request("/books/add", { method: "POST", body: form, isForm: true });
  },
  startEmbed: (force = false, file_names = null) =>
    request("/books/embed", { method: "POST", body: { force, file_names } }),

  // ── Jobs (generic polling) ───────────────────────────────────────────
  getJob: (jobId) => request(`/jobs/${jobId}`),

  // ── Query ─────────────────────────────────────────────────────────────
  startRagQuery: (question, books, model, k, max_tokens, chapter, use_google_search, rerank_model, max_passages, history, lesson,
                  thinking = "auto", search_type = "similarity", variety_pct = 50, chapters = null) =>
    request("/query/rag", {
      method: "POST",
      // lesson: null, or { whole_chapter, lesson_minutes, include_exercises }
      // thinking: "auto" | "default" | "minimal" | "low" | "medium" | "high"
      // search_type: "similarity" | "mmr"; variety_pct (MMR only): 0–100
      // chapters: {file_name: chapter} for up to 3 books (chapter: the one book's chapter, for lessons)
      body: { question, books, model, k, max_tokens, chapter, use_google_search, rerank_model, max_passages, history,
              thinking, search_type, variety_pct, chapters, ...(lesson || {}) },
    }),

  // ── Export ────────────────────────────────────────────────────────────
  exportPdf: (question, answer, filename, model) =>
    request("/export/pdf", { method: "POST", body: { question, answer, filename, model } }),
  // kind: "query" → Saved Queries; "questions" → Saved Questions
  saveAnalysis: (question, answer, books, model, prompts = [], chapter = null, kind = "query") =>
    request("/export/save-analysis", { method: "POST", body: { question, answer, books, model, prompts, chapter, kind } }),
  // 🧩 Embed lecture: search a saved lecture by meaning during a class
  lectureIndexSettings: () => request("/export/lecture-index-settings"),
  lectureIndexStatus: (id) => request(`/export/history/${encodeURIComponent(id)}/lecture-index`),
  buildLectureIndex: (id, chunk_size) =>
    request(`/export/history/${encodeURIComponent(id)}/lecture-index`, { method: "POST", body: { chunk_size } }),
  getAnalysisHistory: (books) => {
    const params = new URLSearchParams();
    books.forEach((b) => params.append("books", b));
    return request(`/export/history?${params.toString()}`);
  },
  downloadAnalysis: (path) =>
    request(`/export/download-analysis?${new URLSearchParams({ path }).toString()}`),
  deleteAnalysis: (recordId) =>
    request(`/export/history/${encodeURIComponent(recordId)}`, { method: "DELETE" }),
  // Teacher voice (Gemini TTS). confirm=false → {status:"ready"|"running"|"estimate", ...}
  teacherAudio: (recordId, confirm = false) =>
    request(`/export/history/${encodeURIComponent(recordId)}/teacher-audio`, { method: "POST", body: { confirm } }),
  // ── Classroom ─────────────────────────────────────────────────────────
  // Teacher (logged in)
  startClass: (record_id, mode, threshold, model_id = null, rerank_model = null) =>
    request("/classroom/start", { method: "POST", body: { record_id, mode, threshold, model_id, rerank_model } }),
  myClasses: () => request("/classroom/mine"),
  // board_v: the version of the board this page has; the board comes back only when it changed
  classTeacherState: (code, since = 0, board_v = -1) =>
    request(`/classroom/${encodeURIComponent(code)}/teacher-state?since=${since}&board_v=${board_v}`),
  classBoardWrite: (code, item) =>
    request(`/classroom/${encodeURIComponent(code)}/board`, { method: "POST", body: item }),
  // 📺 action: open (cue_id) | play | pause | seek | sync | close — students' players follow
  classVideo: (code, action, cue_id = "", position = null, autoplay = false) =>
    request(`/classroom/${encodeURIComponent(code)}/video`, { method: "POST", body: { action, cue_id, position, autoplay } }),
  classBoardErase: (code, id) =>
    request(`/classroom/${encodeURIComponent(code)}/board/${encodeURIComponent(id)}`, { method: "DELETE" }),
  // 🧑‍🏫 A lecture's board (saved query)
  getBoard: (recordId) => request(`/export/history/${encodeURIComponent(recordId)}/board`),
  makeBoard: (recordId, model, thinking = "auto") =>
    request(`/export/history/${encodeURIComponent(recordId)}/board`, { method: "POST", body: { model, thinking } }),
  // 🎬 Lecture video (MP4): the board in chalk with the teacher's voice
  makeLectureVideo: (recordId) =>
    request(`/export/history/${encodeURIComponent(recordId)}/lecture-video`, { method: "POST" }),
  downloadLectureVideo: (path) => request(`/export/lecture-video?${new URLSearchParams({ path })}`),
  saveBoard: (recordId, cues) =>
    request(`/export/history/${encodeURIComponent(recordId)}/board`, { method: "PUT", body: { cues } }),
  classControl: (code, action, position) =>
    request(`/classroom/${encodeURIComponent(code)}/control`, { method: "POST", body: { action, position } }),
  classTeacherAsk: (code, text) =>
    request(`/classroom/${encodeURIComponent(code)}/teacher-question`, { method: "POST", body: { text } }),
  classSettings: (code, settings) =>
    request(`/classroom/${encodeURIComponent(code)}/settings`, { method: "POST", body: settings }),
  classAnswerNow: (code) => request(`/classroom/${encodeURIComponent(code)}/answer-now`, { method: "POST" }),
  classRemove: (code, student_id) =>
    request(`/classroom/${encodeURIComponent(code)}/remove`, { method: "POST", body: { student_id } }),
  classEnd: (code) => request(`/classroom/${encodeURIComponent(code)}/end`, { method: "POST" }),
  // 📝 Exam: run a saved question set (❓ Question) in the class
  classQuestionSets: (code) => request(`/classroom/${encodeURIComponent(code)}/question-sets`),
  // invite: {board, degree, stream} → email each matching student their link (admins only)
  classExamStart: (code, record_id, invite = null) =>
    request(`/classroom/${encodeURIComponent(code)}/exam/start`,
            { method: "POST", body: { record_id, invite, origin: window.location.origin } }),
  classExamInviteOptions: (code, academic = null) =>
    request(`/classroom/${encodeURIComponent(code)}/exam/invite-options` +
            (academic ? `?${new URLSearchParams(academic)}` : "")),
  classExamClose: (code) => request(`/classroom/${encodeURIComponent(code)}/exam/close`, { method: "POST" }),
  classExamAnswer: (code, token, answers, submit = false) =>
    request(`/classroom/${encodeURIComponent(code)}/exam/answer`, { method: "POST", body: { token, answers, submit } }),
  classTeacherAudio: (code) => request(`/classroom/${encodeURIComponent(code)}/teacher-audio`),
  // Students (public — the class link is the invitation; token comes from join)
  classInfo: (code) => request(`/classroom/${encodeURIComponent(code)}/info`),
  classJoin: (code, name) =>
    request(`/classroom/${encodeURIComponent(code)}/join`, { method: "POST", body: { name } }),
  classState: (code, token, since = 0, board_v = -1) =>
    request(`/classroom/${encodeURIComponent(code)}/state?${new URLSearchParams({ token, since, board_v })}`),
  classAsk: (code, token, text) =>
    request(`/classroom/${encodeURIComponent(code)}/question`, { method: "POST", body: { token, text } }),
  classAudio: (code, token) =>
    request(`/classroom/${encodeURIComponent(code)}/audio?${new URLSearchParams({ token })}`),
  downloadTeacherAudio: (path) =>
    request(`/export/teacher-audio?${new URLSearchParams({ path }).toString()}`),

  // ── Word cloud ────────────────────────────────────────────────────────
  getWordcloud: (refresh = false, bookFileNames = []) => {
    const params = new URLSearchParams({ refresh: String(refresh) });
    bookFileNames.forEach((f) => params.append("books", f));
    return request(`/wordcloud?${params.toString()}`);
  },

  // ── Tokens ────────────────────────────────────────────────────────────
  getTokenUsage: () => request("/tokens"),
  resetTokenUsage: () => request("/tokens/reset", { method: "POST" }),

  // ── Payments ──────────────────────────────────────────────────────────
  getPricing: () => request("/payments/pricing"),
  getRankOptions: () => request("/query/rank-options"),
  upsertPricing: (
    model_id,
    pricing_schedule,
    display_name = "",
    model_type = "model",
    billing = "token",
    reasoning = null,       // Model / Read Pages: true / false ("Reasoning Model" Yes/No)
    create = false          // Add Model: fail if this Model Id + Model Type already exists
  ) =>
    request("/payments/pricing", {
      method: "POST",
      body: {
        model_id, display_name, model_type, billing, create,
        reasoning: (model_type === "model" || model_type === "read_pages") ? reasoning : null,
        pricing_schedule: pricing_schedule || [],
      },
    }),
  // An entry is unique by Model Id + Model Type, so delete names both.
  deleteModelPricing: (model_id, model_type = "model") =>
    request(`/payments/pricing/${encodeURIComponent(model_id)}?model_type=${encodeURIComponent(model_type)}`,
            { method: "DELETE" }),
  createCheckout: (amount_usd) =>
    request("/payments/checkout", { method: "POST", body: { amount_usd } }),
  verifyPayment: (order_id, payment_id, signature) =>
    request("/payments/verify", { method: "POST", body: { order_id, payment_id, signature } }),
  getBalance: () => request("/payments/balance"),
  getBillingCatalog: () => request("/payments/catalog"),
  getPaymentHistory: () => request("/payments/history"),
};

/** Poll a background job until it reaches a terminal state.
 *  onProgress(job) is called on every poll; returns the finished job. */
// Checks pause while the tab is hidden or the user is idle (the job keeps running on the
// server) and resume straight away when they come back — see constants/polling.js.
export async function pollJob(jobId, onProgress, intervalMs = 1200) {
  while (true) {
    const job = await api.getJob(jobId);
    onProgress?.(job);
    if (job.status === "done" || job.status === "error") return job;
    await pollDelay(intervalMs);
  }
}

export function setToken(token) {
  localStorage.setItem("br_token", token);
}

export function clearToken() {
  localStorage.removeItem("br_token");
}

export function getStoredToken() {
  return getToken();
}
