import { SEARCH_DEFAULT, VARIETY_DEFAULT } from "./constants/retrieval";
import { useEffect, useState } from "react";
import { useAuth } from "./context/AuthContext";
import AuthPage from "./pages/AuthPage";
import Sidebar from "./components/Sidebar";
import TopNav from "./components/TopNav";
import AddBookPage from "./pages/AddBookPage";
import BookDetailsPage from "./pages/BookDetailsPage";
import QueryRagPage from "./pages/QueryRagPage";
import WordCloudPage from "./pages/WordCloudPage";
import EmbedManagePage from "./pages/EmbedManagePage";
import PaymentPage from "./pages/PaymentPage";
import StudentPage from "./pages/StudentPage";
import AddModelPage from "./pages/AddModelPage";
import UpdateModelPage from "./pages/UpdateModelPage";
import CategoryPage from "./pages/CategoryPage";
import ListMasterPage from "./pages/ListMasterPage";
import ThinkingLevelsPage from "./pages/ThinkingLevelsPage";
import { api } from "./api/client";

// adminOnly groups are hidden entirely for non-admin users (admin !== "Y") —
// new signups default to admin="N" (see backend/app/routers/auth.py), so
// most users only ever see Ask LLM and Payment.
const MENU = [
  {
    id: "book", label: "Book", adminOnly: true,
    children: [
      { id: "add", label: "Add" },
      { id: "details", label: "Details" },
      { id: "embed", label: "Embed/Manage" },
    ],
  },
  {
    id: "askllm", label: "Ask LLM",
    children: [
      { id: "rag", label: "Query Reviews" },
      { id: "wordcloud", label: "Word Cloud" },
    ],
  },
  { id: "student", label: "Student", adminOnly: true },
  { id: "payment", label: "Payment" },
  {
    id: "masters", label: "Masters", adminOnly: true,
    children: [
      { id: "addmodel", label: "Add Model" },
      { id: "updatemodel", label: "Update Model" },
      { id: "boards", label: "Board/University" },
      { id: "streams", label: "Stream" },
      { id: "category", label: "Subject" },
      { id: "degrees", label: "Degree" },
      { id: "thinking", label: "Thinking Levels" },
    ],
  },
];

function visibleMenuFor(isAdmin) {
  return MENU.filter((g) => !g.adminOnly || isAdmin);
}

function flattenLeaves(menu) {
  const leaves = [];
  for (const group of menu) {
    if (group.children) leaves.push(...group.children.map((c) => c.id));
    else leaves.push(group.id);
  }
  return leaves;
}

export default function App() {
  const { user, booting } = useAuth();
  const [tab, setTab] = useState("rag");
  // Side panel: one Model dropdown. That model answers questions and follow-ups, does the
  // follow-up search rewrite and writes Whole chapter lessons.
  const [model, setModel] = useState("");
  const answerModel = model;    // questions, follow-ups, rewrite
  const lessonModel = model;    // Whole chapter lessons
  const selectedModel = model;  // pages with a single model (Direct, Payment, PDF)
  // Sidebar's "Chunks pulled" slider (4-200) — overrides RETRIEVAL_K per
  // query. Lifted up here (not local to Sidebar) since QueryRagPage also
  // needs the current value when it submits a query.
  const [retrievalK, setRetrievalK] = useState(8);
  // null = "not touched": the cap then defaults to books x chunks pulled (no trimming).
  const [maxPassages, setMaxPassages] = useState(null);
  const [selectedBookCount, setSelectedBookCount] = useState(0);
  // Sidebar's "Max Token" slider (1,000-20,000) — overrides the admin's
  // configured Max Token ceiling, but only downward (see invoke_tracked's
  // min() logic) — never lets a query exceed the admin's real limit.
  const [maxTokens, setMaxTokens] = useState(2048);
  // Thinking level for answers and lesson parts: "auto" = config.THINKING_LEVELS per task,
  // "default" = the model's own default, or minimal / low / medium / high.
  const [thinking, setThinking] = useState("auto");
  const [rerankModel, setRerankModel] = useState("none");
  const [searchType, setSearchType] = useState(SEARCH_DEFAULT);   // sidebar "Search"
  const [variety, setVariety] = useState(VARIETY_DEFAULT);        // MMR "Variety", %
  // Bumping this key forces the query pages to re-fetch their book lists
  // after an embed finishes — same effect as the Streamlit app clearing its
  // cached vectorstores/metadata and rerunning.
  const [booksVersion, setBooksVersion] = useState(0);
  const bumpBooksVersion = () => setBooksVersion((v) => v + 1);
  // Bumping this forces Add/Update Model pages to re-fetch the model list
  // after a change, and lets Sidebar's LLM selector pick up new models too.
  const [modelsVersion, setModelsVersion] = useState(0);
  const bumpModelsVersion = () => setModelsVersion((v) => v + 1);
  // Bumped after every RAG/Direct query finishes (success or error) so the
  // Sidebar's balance display refetches and reflects whatever debit just
  // happened, instead of only updating on the next full page load.
  const [balanceVersion, setBalanceVersion] = useState(0);
  const bumpBalanceVersion = () => setBalanceVersion((v) => v + 1);
  // Masters > Thinking Levels: model_id → allowed levels. Every Thinking dropdown is built from it.
  const [thinkingMaster, setThinkingMaster] = useState({});
  const [thinkingVersion, setThinkingVersion] = useState(0);
  // Side-panel Thinking level follows the chosen model; none set up for it → the dropdown is off.
  const thinkingLevels = thinkingMaster[lessonModel] || [];

  const isAdmin = user?.admin === "Y";
  const visibleMenu = visibleMenuFor(isAdmin);
  const visibleLeaves = flattenLeaves(visibleMenu);

  // Defensive: if the current tab isn't reachable (e.g. a different,
  // non-admin user logs in within the same session and `tab` was left on an
  // admin-only leaf), fall back to the first leaf everyone can see.
  useEffect(() => {
    if (user && !visibleLeaves.includes(tab)) {
      setTab(visibleLeaves[0] || "rag");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, isAdmin]);

  // Same underlying issue as the tab fallback above, for a different set
  // of state: App never unmounts across logout/login within one browser
  // session (only `user` changes value), so per-session preferences like
  // the model selection and the Sidebar sliders would otherwise silently
  // carry over from whoever was previously logged in — a real privacy/UX
  // bug (observed directly: logging out and back in as a different user
  // showed the previous user's slider values). Reset on every genuine
  // identity change, keyed on email specifically rather than the `user`
  // object reference (which changes on every login call regardless of
  // whether it's actually a different person).
  useEffect(() => {
    setModel("");
    setRetrievalK(8);
    setMaxPassages(null);
    setMaxTokens(2048);
    setThinking("auto");
    setRerankModel("none");
    setSearchType(SEARCH_DEFAULT);
    setVariety(VARIETY_DEFAULT);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.email]);

  useEffect(() => {
    if (!user) return;
    let alive = true;
    api.listThinkingLevels()
      .then((r) => {
        if (!alive) return;
        const map = {};
        for (const m of r.models || [])   // "Reasoning Model: No" → no Thinking levels offered
          if (m.levels?.length && m.reasoning_flag !== false) map[m.model_id] = m.levels.map((l) => l.name);
        setThinkingMaster(map);
      })
      .catch(() => alive && setThinkingMaster({}));
    return () => { alive = false; };
  }, [user?.email, thinkingVersion, modelsVersion]);

  // A specific level the newly selected model doesn't allow falls back to Auto.
  useEffect(() => {
    if (!["auto", "default"].includes(thinking) && !thinkingLevels.includes(thinking)) setThinking("auto");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lessonModel, thinkingMaster]);

  if (booting) return <div className="spinner" style={{ padding: 40 }}>Loading…</div>;
  if (!user) return <AuthPage />;

  return (
    <div className="app-shell">
      <Sidebar
        model={model}
        onModelChange={setModel}
        modelsVersion={modelsVersion}
        balanceRefreshKey={balanceVersion}
        retrievalK={retrievalK}
        onRetrievalKChange={setRetrievalK}
        maxPassages={maxPassages}
        selectedBookCount={selectedBookCount}
        onMaxPassagesChange={setMaxPassages}
        maxTokens={maxTokens}
        onMaxTokensChange={setMaxTokens}
        thinking={thinking}
        onThinkingChange={setThinking}
        thinkingLevels={thinkingLevels}
        rerankModel={rerankModel}
        onRerankModelChange={setRerankModel}
        searchType={searchType}
        onSearchTypeChange={setSearchType}
        variety={variety}
        onVarietyChange={setVariety}
      />

      <main className="main-content">
        <div className="app-title">
          📚 Book Review Analysis
        </div>
        <div className="app-subtitle">AI-powered RAG over your book reviews — powered by Gemini Embeddings &amp; FAISS</div>
        <hr className="md-divider" />

        <TopNav menu={visibleMenu} activeId={tab} onSelect={setTab} />

        {tab === "add" && isAdmin && <AddBookPage onBooksChanged={bumpBooksVersion} />}
        {tab === "details" && isAdmin && <BookDetailsPage onBooksChanged={bumpBooksVersion} />}
        {tab === "rag" && <QueryRagPage key={booksVersion} selectedModel={answerModel} lessonModel={lessonModel} thinkingMaster={thinkingMaster} retrievalK={retrievalK} maxPassages={maxPassages} onSelectedCountChange={setSelectedBookCount} maxTokens={maxTokens} rerankModel={rerankModel} searchType={searchType} variety={variety} thinking={thinking} thinkingLevels={thinkingLevels} onQueryComplete={bumpBalanceVersion} />}
        {tab === "wordcloud" && <WordCloudPage />}
        {tab === "embed" && isAdmin && <EmbedManagePage key={booksVersion} />}
        {tab === "student" && isAdmin && <StudentPage />}
        {tab === "payment" && <PaymentPage selectedModel={selectedModel} rerankModel={rerankModel} onPaymentComplete={bumpBalanceVersion} />}
        {tab === "addmodel" && isAdmin && <AddModelPage onModelsChanged={bumpModelsVersion} />}
        {tab === "updatemodel" && isAdmin && <UpdateModelPage onModelsChanged={bumpModelsVersion} />}
        {tab === "category" && isAdmin && <CategoryPage />}
        {tab === "boards" && isAdmin && <ListMasterPage kind="boards" title="Board/University" placeholder="New board or university, e.g. CBSE or University of Delhi" />}
        {tab === "streams" && isAdmin && <ListMasterPage kind="streams" title="Stream" placeholder="New stream, e.g. Science" />}
        {tab === "degrees" && isAdmin && <ListMasterPage kind="degrees" title="Degree" placeholder="New degree, e.g. B.Sc." />}
        {tab === "thinking" && isAdmin && <ThinkingLevelsPage onChanged={() => setThinkingVersion((v) => v + 1)} />}
      </main>
    </div>
  );
}
