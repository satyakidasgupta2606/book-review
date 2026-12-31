import { SEARCH_TYPES } from "../constants/retrieval";
import { useEffect, useState } from "react";
import { useAuth } from "../context/AuthContext";
import { api } from "../api/client";
import ProfileModal from "./ProfileModal";
import { RERANK_NONE, rankHelp, effectiveMaxPassages, MAX_PASSAGES_CEILING } from "../constants/rerank";

// Costs are tracked in US$ (how the AI providers price things) but shown in rupees.
const inr = (usd, rate) => {
  const v = (usd || 0) * (rate || 0);
  return `₹${v.toLocaleString("en-IN", { minimumFractionDigits: v >= 0.01 || v === 0 ? 2 : 4, maximumFractionDigits: v >= 0.01 || v === 0 ? 2 : 4 })}`;
};

export default function Sidebar({ model, onModelChange, modelsVersion, balanceRefreshKey, retrievalK, onRetrievalKChange, maxPassages, onMaxPassagesChange, selectedBookCount, maxTokens, onMaxTokensChange, rerankModel, onRerankModelChange, searchType = "similarity", onSearchTypeChange, variety = 50, onVarietyChange, thinking, onThinkingChange, thinkingLevels = [] }) {
  const { user, logout } = useAuth();
  const [tokenUsage, setTokenUsage] = useState(null);
  const [showTokens, setShowTokens] = useState(true);
  const [models, setModels] = useState([]);
  const [rankModels, setRankModels] = useState([]);   // Masters entries with Model Type = Rank
  const [credit, setCredit] = useState(null);
  const [creditError, setCreditError] = useState("");
  const [showProfileModal, setShowProfileModal] = useState(false);

  useEffect(() => {
    refreshTokens();
  }, []);

  useEffect(() => {
    loadModels();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modelsVersion]);

  const anyModel = model;
  useEffect(() => {
    if (model) refreshCredit(model);
    refreshTokens();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, balanceRefreshKey]);

  async function loadModels() {
    try {
      // Only chat models are selectable here — Embed/Rank entries just carry prices.
      const all = await api.getPricing();
      const rows = all.filter((m) => (m.model_type || "model") === "model");
      let ranks = [];
      try { ranks = await api.getRankOptions(); } catch { /* dropdown just shows "No re-ranking" */ }
      setModels(rows);
      setRankModels(ranks);
      if (rerankModel !== "none" && !ranks.some((m) => m.model_id === rerankModel && m.available)) onRerankModelChange("none");
      // Keep the choice while that model exists; else start with the first one.
      if (!rows.some((m) => m.model_id === model)) onModelChange(rows.length ? rows[0].model_id : "");
    } catch {
      /* Pricing tab may not be set up yet — LLM selector just stays empty */
    }
  }

  async function refreshCredit(modelId) {
    setCreditError("");
    try {
      setCredit(await api.getBalance());
    } catch (ex) {
      setCredit(null);
      setCreditError(ex.message || "Failed to load remaining credit.");
    }
  }

  async function refreshTokens() {
    try {
      setTokenUsage(await api.getTokenUsage());
    } catch {
      /* not fatal — sidebar just shows nothing */
    }
  }

  return (
    <aside className="sidebar">
      <button className="btn btn-secondary btn-block" onClick={() => setShowTokens((s) => !s)}>
        {showTokens ? "🔢 Hide Token Usage" : "🔢 Show Token Usage"}
      </button>

      {showTokens && tokenUsage && (
        <div className="token-panel">
          <div className="token-grid">
            <div className="token-cell">
              <div className="token-cell-label">📥 Input</div>
              <div className="token-cell-value">{tokenUsage.totals.input.toLocaleString()}</div>
            </div>
            <div className="token-cell" title="Output tokens, including thinking tokens (both are billed at the output price)">
              <div className="token-cell-label">📤 Output</div>
              <div className="token-cell-value">{tokenUsage.totals.output.toLocaleString()}</div>
            </div>
            <div className="token-cell" title="Thinking (reasoning) tokens. Already included in Output; shown separately so you can see how much the thinking level costs.">
              <div className="token-cell-label">🧠 Thinking</div>
              <div className="token-cell-value">{(tokenUsage.totals.reasoning || 0).toLocaleString()}</div>
            </div>
            <div className="token-cell">
              <div className="token-cell-label">∑ Total</div>
              <div className="token-cell-value">{tokenUsage.totals.total.toLocaleString()}</div>
            </div>
          </div>
          <div style={{ fontSize: 10, color: "#4A5568", textAlign: "right", marginBottom: 6 }}>
            {tokenUsage.totals.calls} call(s) this session · Charged:{" "}
            <b style={{ color: "#C8B89A" }}>{inr(tokenUsage.totals.cost_usd, tokenUsage.usd_to_inr_rate)}</b>
          </div>
          {tokenUsage.log.slice(0, 8).map((entry, i) => (
            <div className="token-log-entry" key={i}>
              <span className="token-log-label">{entry.label}</span>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8 }}>
                <span className="token-log-nums">
                  📥 {entry.input.toLocaleString()} &nbsp; 📤 {entry.output.toLocaleString()}
                  {entry.reasoning ? <span title="Thinking tokens, included in Output"> (🧠 {entry.reasoning.toLocaleString()})</span> : null}
                  &nbsp; ∑ {entry.total.toLocaleString()}
                  {entry.estimated ? " ≈" : ""}
                  {entry.truncated ? <span title="Stopped at the output limit (Max Token or remaining balance)"> ✂️</span> : null} &nbsp; {inr(entry.cost_usd, tokenUsage.usd_to_inr_rate)}
                </span>
                <span className="token-log-time">{entry.timestamp} • {entry.elapsed_s}s</span>
              </div>
            </div>
          ))}
          <button className="btn btn-secondary btn-block" onClick={async () => { await api.resetTokenUsage(); refreshTokens(); }}>
            🗑️ Clear log
          </button>
        </div>
      )}

      {creditError && (
        <div style={{ fontSize: "0.75rem", color: "#F87171", marginTop: 10, padding: "6px 10px",
                     border: "1px solid #7F1D1D", borderRadius: 6, background: "rgba(239,68,68,0.08)" }}>
          ⚠️ {creditError}
        </div>
      )}

      {credit && (
        <div className="token-panel" style={{ marginTop: 10 }}>
          {credit.has_balance ? (
            <div className="token-cell">
              <div className="token-cell-label">💳 Your balance</div>
              <div className="token-cell-value">
                ₹{credit.balance_inr.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
              </div>
            </div>
          ) : (
            <div style={{ fontSize: "0.78rem", color: "#F87171", textAlign: "center" }}>
              Balance is ₹0 — visit Payment to top up.
            </div>
          )}
        </div>
      )}

      <div className="md-divider" />
      <label>Model</label>
      {models.length === 0 ? (
        <div style={{ fontSize: "0.78rem", color: "#7A8FA6" }}>No models configured yet.</div>
      ) : (
        <select value={model} onChange={(e) => onModelChange(e.target.value)}>
          {models.map((m) => (
            <option key={m.model_id} value={m.model_id}>
              {(m.display_name || m.model_id) + (m.reasoning === true ? " · reasoning" : "")}
            </option>
          ))}
        </select>
      )}

      {(() => {
        const hasLevels = thinkingLevels.length > 0;
        return (
          <div style={{ marginTop: 12 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ margin: 0 }}>Thinking level</label>
              <span
                title={"How much the model reasons before it answers. Thinking tokens are billed as OUTPUT, so a lower level costs less and answers faster; raise it for hard derivations or multi-step reasoning.\n\nAuto: the app picks per task (THINKING_LEVELS in config.py): Low for Whole chapter lessons, the model's own default for questions and follow-ups.\nModel default: send no thinking setting; the provider decides.\nA level: use it for answers and lessons alike.\n\nThe levels come from Masters → Thinking Levels. A model with none there, or marked Reasoning Model = No, has this dropdown switched off."}
                style={{
                  display: "inline-flex", alignItems: "center", justifyContent: "center",
                  width: 15, height: 15, borderRadius: "50%", border: "1px solid #4A5568",
                  color: "#7A8FA6", fontSize: "0.68rem", cursor: "help", flexShrink: 0,
                }}
              >
                ?
              </span>
            </div>
            <select value={hasLevels ? thinking : "default"} onChange={(e) => onThinkingChange(e.target.value)}
                    disabled={!hasLevels}>
              <option value="auto">Auto (app setting per task)</option>
              <option value="default">Model default</option>
              {thinkingLevels.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
            {!hasLevels && (
              <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
                {anyModel ? "No thinking levels set up for this model (Masters → Thinking Levels)."
                               : "Select a model first."}
              </div>
            )}
          </div>
        );
      })()}

      <details style={{ marginTop: 14, border: "1px solid #1E3448", borderRadius: 8, padding: "10px 12px" }}>
        <summary style={{ cursor: "pointer", fontWeight: 700, fontSize: "0.95rem" }}>Retrieval settings</summary>
      <div style={{ marginTop: 14 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <label style={{ margin: 0 }}>Chunks pulled per Query</label>
          <span
            title="How many text chunks the RAG retriever pulls per book for each question. Higher values can surface more comprehensive answers for broad questions, at the cost of more tokens (and credit) used per query."
            style={{
              display: "inline-flex", alignItems: "center", justifyContent: "center",
              width: 15, height: 15, borderRadius: "50%", border: "1px solid #4A5568",
              color: "#7A8FA6", fontSize: "0.68rem", cursor: "help", flexShrink: 0,
            }}
          >
            ?
          </span>
        </div>
        <div style={{ textAlign: "center", color: "#FF6B00", fontWeight: 700, fontSize: "1.05rem", margin: "4px 0" }}>
          {retrievalK}
        </div>
        <input
          type="range"
          min={4}
          max={200}
          value={retrievalK}
          onChange={(e) => onRetrievalKChange(Number(e.target.value))}
          style={{ width: "100%", accentColor: "#FF6B00" }}
        />
        <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.62rem", color: "#4A5568" }}>
          <span>4</span>
          <span>200</span>
        </div>
        <div style={{ fontSize: "0.72rem", color: "#FBBF24", marginTop: 4 }}>
          ⚠️ Higher number of chunks, more token used
        </div>
      </div>

      <div style={{ marginTop: 14 }}>
        <label style={{ margin: 0 }}>Search</label>
        <select value={searchType} onChange={(e) => onSearchTypeChange(e.target.value)} style={{ marginTop: 4 }}>
          {SEARCH_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
        </select>
        <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
          {SEARCH_TYPES.find((t) => t.value === searchType)?.help}
        </div>
      </div>

      {searchType === "mmr" && (
        <div style={{ marginTop: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <label htmlFor="mmr-variety" style={{ margin: 0 }}>Variety</label>
            <span
              title="How different the chosen chunks should be from each other. 0 = only the closest chunks (like Similarity); 100 = as varied as possible, even if less close. 50 balances the two."
              style={{
                display: "inline-flex", alignItems: "center", justifyContent: "center",
                width: 15, height: 15, borderRadius: "50%", border: "1px solid #4A5568",
                color: "#7A8FA6", fontSize: "0.68rem", cursor: "help", flexShrink: 0,
              }}
            >
              ?
            </span>
          </div>
          <div style={{ textAlign: "center", fontWeight: 700, color: "#F97316", fontSize: "0.9rem" }}>{variety}</div>
          <input id="mmr-variety" type="range" min={0} max={100} step={5} value={variety}
                 onChange={(e) => onVarietyChange(Number(e.target.value))} style={{ width: "100%" }} />
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.68rem", color: "#4A5568" }}>
            <span>0</span><span>100</span>
          </div>
        </div>
      )}

      <div style={{ marginTop: 14 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <label style={{ margin: 0 }}>Rank passages with</label>
          <span
            title="After the search finds candidate passages, a ranking method re-orders them by how well they match your question, and when more passages are found than 'Max passages sent to the AI' (2+ books), only the best go to the AI."
            style={{
              display: "inline-flex", alignItems: "center", justifyContent: "center",
              width: 15, height: 15, borderRadius: "50%", border: "1px solid #4A5568",
              color: "#7A8FA6", fontSize: "0.68rem", cursor: "help", flexShrink: 0,
            }}
          >
            ?
          </span>
        </div>
        <select value={rerankModel} onChange={(e) => onRerankModelChange(e.target.value)} style={{ marginTop: 4 }}>
          <option value={RERANK_NONE.value}>{RERANK_NONE.label}</option>
          {rankModels.map((m) => (
            <option key={m.model_id} value={m.model_id} disabled={!m.available} title={m.reason || ""}>
              {m.display_name || m.model_id}{m.available ? "" : " — unavailable"}
            </option>
          ))}
        </select>
        {rankModels.filter((m) => !m.available).map((m) => (
          <div key={m.model_id} style={{ fontSize: "0.72rem", color: "#FBBF24", marginTop: 4 }}>
            ⚠️ {m.display_name || m.model_id}: {m.reason}
          </div>
        ))}
        <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
          {rerankModel === "none" ? RERANK_NONE.help : rankHelp(rerankModel)}
        </div>
        {rankModels.length === 0 && (
          <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
            No ranking models yet — an admin can add one in Masters → Add Model (Model Type: Rank).
          </div>
        )}
      </div>

      {selectedBookCount > 1 && (() => {
        const sent = effectiveMaxPassages(maxPassages, retrievalK, selectedBookCount);
        return (
          <div style={{ marginTop: 14 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ margin: 0 }}>Max passages sent to the AI</label>
              <span
                title="Total passages sent to the AI across all selected books. When more passages are pulled than this, only the best are kept (ordered by the 'Rank passages with' method, or by similarity if none). If fewer are pulled, ranking is not needed."
                style={{
                  display: "inline-flex", alignItems: "center", justifyContent: "center",
                  width: 15, height: 15, borderRadius: "50%", border: "1px solid #4A5568",
                  color: "#7A8FA6", fontSize: "0.68rem", cursor: "help", flexShrink: 0,
                }}
              >
                ?
              </span>
            </div>
            <div style={{ textAlign: "center", color: "#FF6B00", fontWeight: 700, fontSize: "1.05rem", margin: "4px 0" }}>
              {sent}
            </div>
            <input
              type="range"
              min={retrievalK}
              max={MAX_PASSAGES_CEILING}
              value={sent}
              onChange={(e) => onMaxPassagesChange(Number(e.target.value))}
              style={{ width: "100%", accentColor: "#FF6B00" }}
            />
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.62rem", color: "#4A5568" }}>
              <span>{retrievalK}</span>
              <span>{MAX_PASSAGES_CEILING}</span>
            </div>
            <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
              Total across all {selectedBookCount} books. If fewer passages are found, ranking is not needed.
            </div>
          </div>
        );
      })()}

      <div style={{ marginTop: 14 }}>
        <label style={{ margin: 0 }}>Max Token</label>
        <div style={{ textAlign: "center", color: "#FF6B00", fontWeight: 700, fontSize: "1.05rem", margin: "4px 0" }}>
          {maxTokens}
        </div>
        <input
          type="range"
          min={1000}
          max={20000}
          value={maxTokens}
          onChange={(e) => onMaxTokensChange(Number(e.target.value))}
          style={{ width: "100%", accentColor: "#FF6B00" }}
        />
        <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.62rem", color: "#4A5568" }}>
          <span>1000</span>
          <span>20000</span>
        </div>
        <div style={{ fontSize: "0.72rem", color: "#FBBF24", marginTop: 4 }}>
          ⚠️ For bigger output increase Max Token. However it will consume more token
        </div>
      </div>
      </details>


      <div className="md-divider" />

      <button className="btn btn-secondary btn-block" onClick={() => setShowProfileModal(true)}>
        👤 {user?.display_name || user?.email}
      </button>
      {showProfileModal && <ProfileModal onClose={() => setShowProfileModal(false)} />}

      <div className="md-divider" />
      <button className="btn btn-secondary btn-block" onClick={logout}>⏻ Logout</button>
    </aside>
  );
}
