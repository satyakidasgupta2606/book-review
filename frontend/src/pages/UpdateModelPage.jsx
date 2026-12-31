import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";

const PAGE_SIZE = 50;
const SUGGESTION_LIMIT = 25;

function todayIso() {
  return new Date().toISOString().slice(0, 10);
}

function minFutureDate() {
  const d = new Date();
  d.setDate(d.getDate() + 2);
  return d.toISOString().slice(0, 10);
}

function emptyPricingRow() {
  return { input_price_usd: "", input_token_limit: "", output_price_usd: "", output_token_limit: "", effective_date: todayIso() };
}

// A model entry is unique by Model Id + Model Type (one model can be both a Model and Read Pages).
const keyOf = (m) => `${m.model_type || "model"}|${m.model_id}`;

export default function UpdateModelPage({ onModelsChanged }) {
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState("all");   // all | model | embed | rank
  const [filteredAll, setFilteredAll] = useState([]);
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(null);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [expandedId, setExpandedId] = useState(null);
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editBilling, setEditBilling] = useState("token");
  const [editModelType, setEditModelType] = useState("model");
  const [editReasoning, setEditReasoning] = useState("");   // "yes" | "no" | "" (not set yet)
  const [editPricingSchedule, setEditPricingSchedule] = useState([emptyPricingRow()]);
  const [rowBusy, setRowBusy] = useState(false);
  const [rowError, setRowError] = useState("");
  const [rowMessage, setRowMessage] = useState("");

  const [suggestions, setSuggestions] = useState([]);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const [suggestionsLoading, setSuggestionsLoading] = useState(false);
  const searchBoxRef = useRef(null);
  // Cached once, lazily, on first search-box interaction — getPricing()
  // has no server-side search support at all (unlike books' search
  // endpoint), it always returns everything, so there's no reason to
  // refetch it on every keystroke. Filtering for both the dropdown
  // suggestions and the main Search/Show All list happens entirely
  // client-side against this cache.
  const allModelsRef = useRef(null);

  async function getAllModelsCached() {
    if (allModelsRef.current) return allModelsRef.current;
    const rows = await api.getPricing();
    allModelsRef.current = rows;
    return rows;
  }

  function paginate(list, targetPage) {
    const totalCount = list.length;
    const pages = Math.max(1, Math.ceil(totalCount / PAGE_SIZE));
    const clampedPage = Math.min(Math.max(1, targetPage), pages);
    const start = (clampedPage - 1) * PAGE_SIZE;
    setItems(list.slice(start, start + PAGE_SIZE));
    setTotal(totalCount);
    setTotalPages(pages);
    setPage(clampedPage);
    setExpandedId(null);
  }

  // Entries saved before Model Type existed have no model_type — they are chat models.
  function matches(m, needle, type) {
    if (type !== "all" && (m.model_type || "model") !== type) return false;
    return !needle
      || (m.display_name || "").toLowerCase().includes(needle)
      || (m.model_id || "").toLowerCase().includes(needle);
  }

  async function runSearch(q, type = typeFilter) {
    setLoading(true);
    setError("");
    try {
      const rows = await getAllModelsCached();
      const needle = q.trim().toLowerCase();
      const filtered = rows.filter((m) => matches(m, needle, type));
      setFilteredAll(filtered);
      paginate(filtered, 1);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }

  function handleSearch() {
    setSuggestionsOpen(false);
    runSearch(query);
  }

  function handleShowAll() {
    setQuery("");
    setSuggestionsOpen(false);
    runSearch("");
  }

  // Show every model as soon as the page opens (same as pressing Show All).
  useEffect(() => {
    runSearch("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Instant, client-side suggestions — no debounce needed since this
  // filters the already-cached full list rather than hitting the
  // backend, unlike Book Details' equivalent dropdown which genuinely
  // has a per-keystroke network call to debounce.
  useEffect(() => {
    if (!query.trim()) {
      setSuggestions([]);
      return;
    }
    let cancelled = false;
    setSuggestionsLoading(true);
    getAllModelsCached()
      .then((rows) => {
        if (cancelled) return;
        const needle = query.trim().toLowerCase();
        const found = rows.filter((m) => matches(m, needle, typeFilter)).slice(0, SUGGESTION_LIMIT);
        setSuggestions(found);
        setSuggestionsOpen(true);
      })
      .catch(() => { if (!cancelled) setSuggestions([]); })
      .finally(() => { if (!cancelled) setSuggestionsLoading(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, typeFilter]);

  // Changing the type re-filters the list straight away once one is showing.
  function handleTypeChange(type) {
    setTypeFilter(type);
    setSuggestionsOpen(false);
    if (total !== null) runSearch(query, type);
  }

  // Closes the suggestions dropdown on an outside click — same pattern
  // as Book Details' equivalent dropdown.
  useEffect(() => {
    function handleClickOutside(e) {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target)) {
        setSuggestionsOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  function selectSuggestion(model) {
    // Jumps straight to the picked model's expanded details, as the only
    // item shown — same behavior as Book Details' equivalent dropdown.
    setItems([model]);
    setFilteredAll([model]);
    setTotal(1);
    setPage(1);
    setTotalPages(1);
    setQuery("");
    setSuggestions([]);
    setSuggestionsOpen(false);
    toggleExpand(model);
  }

  function clearQuery() {
    setQuery("");
    setSuggestions([]);
    setSuggestionsOpen(false);
  }

  function goPrev() {
    if (page > 1) paginate(filteredAll, page - 1);
  }

  function goNext() {
    if (page < totalPages) paginate(filteredAll, page + 1);
  }

  function toggleExpand(m) {
    setRowError("");
    setRowMessage("");
    if (expandedId === keyOf(m)) {
      setExpandedId(null);
      return;
    }
    setExpandedId(keyOf(m));
    setEditDisplayName(m.display_name || "");
    setEditBilling(m.billing || "token");
    setEditModelType(m.model_type || "model");
    setEditReasoning(m.reasoning === true ? "yes" : m.reasoning === false ? "no" : "");

    const existingPricing = (m.pricing_schedule || []).map((e) => ({
      input_price_usd: String(e.input_price_usd ?? ""),
      input_token_limit: String(e.input_token_limit ?? ""),
      output_price_usd: String(e.output_price_usd ?? ""),
      output_token_limit: String(e.output_token_limit ?? ""),
      effective_date: e.effective_date || "",
    }));
    setEditPricingSchedule(existingPricing.length ? existingPricing : [emptyPricingRow()]);
  }

  function updatePricingRow(i, field, value) {
    setEditPricingSchedule((rows) => rows.map((r, idx) => (idx === i ? { ...r, [field]: value } : r)));
  }
  function addPricingRow() {
    setEditPricingSchedule((rows) => [...rows, emptyPricingRow()]);
  }
  function removePricingRow(i) {
    setEditPricingSchedule((rows) => (rows.length === 1 ? rows : rows.filter((_, idx) => idx !== i)));
  }

  function patchLocal(key, patch) {
    setItems((prev) => prev.map((m) => (keyOf(m) === key ? { ...m, ...patch } : m)));
    setFilteredAll((prev) => prev.map((m) => (keyOf(m) === key ? { ...m, ...patch } : m)));
    allModelsRef.current = null;  // invalidate — the cache would otherwise still show pre-save values
  }

  async function handleSave(model) {
    const modelId = model.model_id;
    setRowError("");
    setRowMessage("");
    if (!editDisplayName.trim()) return setRowError("Display Name cannot be empty.");

    const currentModel = model;
    const perSearch = editModelType === "rank" && editBilling === "search";
    const originalPricingDates = new Set((currentModel?.pricing_schedule || []).map((e) => e.effective_date));
    const today = todayIso();
    const minFuture = minFutureDate();

    const parsedPricing = [];
    let hasCurrentlyEffective = false;
    for (let i = 0; i < editPricingSchedule.length; i++) {
      const r = editPricingSchedule[i];
      const inPrice = parseFloat(r.input_price_usd);
      const inLimit = parseInt(r.input_token_limit, 10);
      const outPrice = perSearch ? 0 : parseFloat(r.output_price_usd);
      const outLimit = perSearch ? 1 : parseInt(r.output_token_limit, 10);
      const strict = editModelType === "model";
      if (strict ? !(inPrice > 0) : !(inPrice >= 0)) return setRowError(`Pricing row ${i + 1}: Input Token Price must be ${strict ? "greater than 0" : "0 or more"}.`);
      if (!(inLimit >= 0)) return setRowError(`Pricing row ${i + 1}: Input Token Limit must be 0 or more.`);
      if (strict ? !(outPrice > 0) : !(outPrice >= 0)) return setRowError(`Pricing row ${i + 1}: Output Token Price must be ${strict ? "greater than 0" : "0 or more"}.`);
      if (!(outLimit >= 0)) return setRowError(`Pricing row ${i + 1}: Output Token Limit must be 0 or more.`);
      if (!r.effective_date) return setRowError(`Pricing row ${i + 1}: Effective Date is required.`);
      if (r.effective_date <= today) {
        hasCurrentlyEffective = true;
      } else if (!originalPricingDates.has(r.effective_date) && r.effective_date < minFuture) {
        return setRowError(`Pricing row ${i + 1}: a future rate change must be at least 2 days from today (on or after ${minFuture}).`);
      }
      parsedPricing.push({
        input_price_usd: inPrice, input_token_limit: inLimit,
        output_price_usd: outPrice, output_token_limit: outLimit,
        effective_date: r.effective_date,
      });
    }
    if (!hasCurrentlyEffective) {
      return setRowError("At least one pricing row must be dated today or earlier — every row is in the future.");
    }

    if ((editModelType === "model" || editModelType === "read_pages") && !editReasoning) {
      setRowError("Choose Reasoning Model: Yes or No.");
      return;
    }
    setRowBusy(true);
    try {
      const updated = await api.upsertPricing(
        modelId, parsedPricing, editDisplayName.trim(), editModelType,
        editModelType === "rank" ? editBilling : "token",
        (editModelType === "model" || editModelType === "read_pages") ? editReasoning === "yes" : null
      );
      patchLocal(keyOf(model), updated);
      setRowMessage("Saved.");
      onModelsChanged?.();
    } catch (ex) {
      setRowError(ex.message);
    } finally {
      setRowBusy(false);
    }
  }

  async function handleDelete(model) {
    const { model_id: modelId, display_name: displayName } = model;
    if (!window.confirm(`Delete "${displayName || modelId}"? This removes it from the model catalog permanently.`)) {
      return;
    }
    setRowBusy(true);
    setRowError("");
    try {
      await api.deleteModelPricing(modelId, model.model_type || "model");
      setItems((prev) => prev.filter((m) => keyOf(m) !== keyOf(model)));
      setFilteredAll((prev) => prev.filter((m) => keyOf(m) !== keyOf(model)));
      allModelsRef.current = null;  // invalidate — the cache would otherwise still show the deleted model
      setTotal((t) => (t !== null ? t - 1 : t));
      setExpandedId(null);
      onModelsChanged?.();
    } catch (ex) {
      setRowError(ex.message);
    } finally {
      setRowBusy(false);
    }
  }

  return (
    <div>
      <p className="section-title">Update Model</p>

      <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
        <select
          value={typeFilter}
          onChange={(e) => handleTypeChange(e.target.value)}
          aria-label="Model type"
          style={{ flex: "0 0 150px" }}
        >
          <option value="all">All types</option>
          <option value="model">Model</option>
          <option value="embed">Embed</option>
          <option value="rank">Rank</option>
          <option value="tts">Voice (TTS)</option>
          <option value="read_pages">Read Pages</option>
        </select>
        <div ref={searchBoxRef} style={{ position: "relative", flex: 1 }}>
          <div style={{ display: "flex", alignItems: "center", position: "relative" }}>
            <input
              type="text"
              placeholder="Search by display name or model id…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onFocus={() => query.trim() && setSuggestionsOpen(true)}
              onKeyDown={(e) => e.key === "Enter" && handleSearch()}
              style={{ flex: 1, paddingRight: 32 }}
            />
            {query && (
              <button
                type="button"
                onClick={clearQuery}
                aria-label="Clear search"
                style={{
                  position: "absolute", right: 8, background: "none", border: "none",
                  color: "#7A8FA6", cursor: "pointer", fontSize: "1rem", padding: 4,
                }}
              >
                ✕
              </button>
            )}
          </div>

          {suggestionsOpen && query.trim() && (
            <div
              className="book-card"
              style={{
                position: "absolute", top: "calc(100% + 4px)", left: 0, right: 0,
                zIndex: 20, padding: 0, maxHeight: 320, overflowY: "auto",
              }}
            >
              {suggestionsLoading && (
                <div style={{ padding: "10px 14px", fontSize: "0.82rem", color: "#7A8FA6" }}>Searching…</div>
              )}
              {!suggestionsLoading && suggestions.length === 0 && (
                <div style={{ padding: "10px 14px", fontSize: "0.82rem", color: "#7A8FA6" }}>
                  No matching models.
                </div>
              )}
              {!suggestionsLoading && suggestions.map((m) => (
                <div
                  key={keyOf(m)}
                  onClick={() => selectSuggestion(m)}
                  style={{
                    padding: "10px 14px", cursor: "pointer", fontSize: "0.85rem",
                    borderBottom: "1px solid #1E3448",
                  }}
                  onMouseDown={(e) => e.preventDefault()}
                >
                  <span style={{ color: "#F0EAD6" }}>{m.display_name || m.model_id}</span>
                  {m.display_name && <span style={{ color: "#7A8FA6" }}> — {m.model_id}</span>}
                  <span style={{ color: "#FBBF24" }}> · {(m.model_type || "model") === "read_pages" ? "read pages" : (m.model_type || "model")}</span>
                </div>
              ))}
            </div>
          )}
        </div>

        <button className="btn" onClick={handleSearch} disabled={loading}>
          🔍 Search
        </button>
        <button className="btn btn-secondary" onClick={handleShowAll} disabled={loading}>
          📋 Show All
        </button>
      </div>

      {loading && <div className="spinner" style={{ marginTop: 12 }}>Loading…</div>}
      {error && <div className="embed-status-error" style={{ marginTop: 12 }}>⚠️ {error}</div>}

      {total !== null && !loading && (
        <>
          <div style={{ fontSize: "0.82rem", color: "#7A8FA6", margin: "12px 0" }}>
            <b style={{ color: "#F0EAD6" }}>{total}</b> record(s) found
          </div>

          {items.length === 0 && (
            <div className="embed-status-warn">No models match your search.</div>
          )}

          {items.map((m) => {
            const isOpen = expandedId === keyOf(m);
            const pricingCount = (m.pricing_schedule || []).length || 1;
            return (
              <div className="book-card" key={keyOf(m)} style={{ padding: 0, overflow: "hidden" }}>
                <div
                  onClick={() => toggleExpand(m)}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 10,
                    padding: "10px 14px",
                    cursor: "pointer",
                    fontSize: "0.85rem",
                    flexWrap: "wrap",
                  }}
                >
                  <span style={{ color: "#7A8FA6", width: 12 }}>{isOpen ? "▾" : "▸"}</span>
                  <span style={{ color: "#FF6B00", fontWeight: 600 }}>🧠 {m.display_name || m.model_id}</span>
                  <span style={{ background: "#16324A", color: "#7DB7F0", borderRadius: 4, padding: "1px 7px",
                                 fontSize: "0.66rem", fontWeight: 700, textTransform: "uppercase" }}>
                    {(m.model_type || "model") === "read_pages" ? "read pages" : (m.model_type || "model")}
                  </span>
                  <span style={{ color: "#4A5568" }}>|</span>
                  <span style={{ color: "#7A8FA6" }}>🆔 {m.model_id}</span>
                  <span style={{ color: "#4A5568" }}>|</span>
                  {m.model_type === "rank" && m.billing === "search" ? (
                    <span>🔎 ${m.input_price_usd} per {Number(m.input_token_limit).toLocaleString()} searches</span>
                  ) : (
                    <>
                      <span>⬇️ In: ${m.input_price_usd}/{Number(m.input_token_limit).toLocaleString()}</span>
                      <span style={{ color: "#4A5568" }}>|</span>
                      <span>⬆️ Out: ${m.output_price_usd}/{Number(m.output_token_limit).toLocaleString()}</span>
                    </>
                  )}
                  <span style={{ color: "#4A5568" }}>|</span>
                  <span style={{ color: "#7A8FA6" }}>
                    📅 {pricingCount} price row{pricingCount === 1 ? "" : "s"}
                  </span>
                </div>

                {isOpen && (
                  <div style={{ borderTop: "1px solid #1E3448", padding: "14px 16px" }}>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr", gap: 14 }}>
                      <div>
                        <label>Model Type</label>
                        {/* Fixed once created — changing it would silently change how the entry is used and billed. */}
                        <select value={editModelType} disabled>
                          <option value="model">Model</option>
                          <option value="embed">Embed</option>
                          <option value="rank">Rank</option>
                          <option value="tts">Voice (TTS)</option>
                          <option value="read_pages">Read Pages</option>
                        </select>
                      </div>
                      {(editModelType === "model" || editModelType === "read_pages") && (
                        <div>
                          <label>Reasoning Model *</label>
                          <select value={editReasoning} onChange={(e) => setEditReasoning(e.target.value)} disabled={rowBusy}>
                            <option value="">— choose —</option>
                            <option value="yes">Yes</option>
                            <option value="no">No</option>
                          </select>
                          <div style={{ fontSize: "0.74rem", color: "#7A8FA6", marginTop: 4 }}>
                            {editModelType === "read_pages"
                              ? <>Yes if the model thinks before answering (e.g. Gemini 2.5 / 3, OpenAI gpt-5 and o-series).
                                  Yes lets you give it thinking levels under Masters → Thinking Levels, and choose one in Add
                                  Book's “Thinking for reading” (Low when none is chosen); No sends no thinking setting.</>
                              : <>Yes if the model thinks before answering (e.g. Gemini 3.x, OpenAI gpt-5 / o-series, Claude with
                                  thinking). Yes enables the Thinking dropdowns and the 🧠 Reasoning button for this model; No sends
                                  no thinking setting.</>}
                          </div>
                          {!editReasoning && (
                            <div style={{ fontSize: "0.74rem", color: "#F6AD55", marginTop: 4 }}>
                              Not set yet: LangChain's model data decides until you choose.
                            </div>
                          )}
                        </div>
                      )}
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 14 }}>
                        <div>
                          <label>Model Id</label>
                          {/* Fixed once created — it's the Firestore key prices and usage are recorded under. */}
                          <input type="text" value={m.model_id} disabled />
                        </div>
                        <div>
                          <label>Display Name</label>
                          <input
                            type="text"
                            value={editDisplayName}
                            onChange={(e) => setEditDisplayName(e.target.value)}
                            disabled={rowBusy}
                          />
                        </div>
                      </div>
                      {editModelType === "rank" && (
                        <div>
                          <label>Billing</label>
                          <select value={editBilling} onChange={(e) => setEditBilling(e.target.value)} disabled={rowBusy}>
                            <option value="token">Per token (e.g. Gemini grading the passages)</option>
                            <option value="search">Per search (e.g. Cohere Rerank — $1 per 1,000 searches)</option>
                          </select>
                        </div>
                      )}
                    </div>

                    <div style={{ height: 16 }} />
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <label style={{ margin: 0 }}>Pricing Schedule</label>
                      <button
                        type="button" className="btn btn-secondary" onClick={addPricingRow}
                        disabled={rowBusy} style={{ padding: "4px 12px", fontSize: "0.8rem" }}
                      >
                        + Add Line Item
                      </button>
                    </div>

                    {editPricingSchedule.map((row, i) => (
                      <div key={i} style={{ display: "grid", gridTemplateColumns: (editModelType === "rank" && editBilling === "search") ? "1fr 1fr 1.1fr auto" : "1fr 1fr 1fr 1fr 1.1fr auto", gap: 8, marginTop: 8, alignItems: "end" }}>
                        <div>
                          {i === 0 && <label style={{ fontSize: "0.72rem" }}>{(editModelType === "rank" && editBilling === "search") ? "Price (US$)" : "Input Price (US$)"}</label>}
                          <input
                            type="number" step="0.0001" min="0" placeholder="0.10"
                            value={row.input_price_usd}
                            onChange={(e) => updatePricingRow(i, "input_price_usd", e.target.value)}
                            disabled={rowBusy}
                          />
                        </div>
                        <div>
                          {i === 0 && <label style={{ fontSize: "0.72rem" }}>{(editModelType === "rank" && editBilling === "search") ? "Per searches" : "Input Token Limit"}</label>}
                          <input
                            type="number" step="1" min="0" placeholder="1000000"
                            value={row.input_token_limit}
                            onChange={(e) => updatePricingRow(i, "input_token_limit", e.target.value)}
                            disabled={rowBusy}
                          />
                        </div>
                        {!(editModelType === "rank" && editBilling === "search") && (<>
                        <div>
                          {i === 0 && <label style={{ fontSize: "0.72rem" }}>Output Price (US$)</label>}
                          <input
                            type="number" step="0.0001" min="0" placeholder="0.40"
                            value={row.output_price_usd}
                            onChange={(e) => updatePricingRow(i, "output_price_usd", e.target.value)}
                            disabled={rowBusy}
                          />
                        </div>
                        <div>
                          {i === 0 && <label style={{ fontSize: "0.72rem" }}>Output Token Limit</label>}
                          <input
                            type="number" step="1" min="0" placeholder="1000000"
                            value={row.output_token_limit}
                            onChange={(e) => updatePricingRow(i, "output_token_limit", e.target.value)}
                            disabled={rowBusy}
                          />
                        </div>
                        </>)}
                        <div>
                          {i === 0 && <label style={{ fontSize: "0.72rem" }}>Effective Date</label>}
                          <input
                            type="date"
                            value={row.effective_date}
                            onChange={(e) => updatePricingRow(i, "effective_date", e.target.value)}
                            disabled={rowBusy}
                          />
                        </div>
                        <button
                          type="button" className="btn btn-secondary" onClick={() => removePricingRow(i)}
                          disabled={rowBusy || editPricingSchedule.length === 1}
                          style={{ padding: "8px 10px", color: "#F87171" }}
                          title="Remove this row"
                        >
                          ✕
                        </button>
                      </div>
                    ))}


                    {rowError && <div className="embed-status-error" style={{ marginTop: 10 }}>⚠️ {rowError}</div>}
                    {rowMessage && <div className="embed-status-ok" style={{ marginTop: 10 }}>✅ {rowMessage}</div>}

                    <div style={{ display: "flex", gap: 10, marginTop: 14 }}>
                      <button className="btn" onClick={() => handleSave(m)} disabled={rowBusy}>
                        💾 Save Changes
                      </button>
                      <button
                        className="btn btn-secondary"
                        onClick={() => handleDelete(m)}
                        disabled={rowBusy}
                        style={{ color: "#F87171" }}
                      >
                        🗑️ Delete Model
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}

          {totalPages > 1 && (
            <div style={{ display: "flex", justifyContent: "center", gap: 12, marginTop: 16 }}>
              <button className="btn btn-secondary" onClick={goPrev} disabled={page <= 1 || loading}>
                ← Prev
              </button>
              <span style={{ fontSize: "0.82rem", color: "#7A8FA6", alignSelf: "center" }}>
                Page {page} of {totalPages}
              </span>
              <button className="btn btn-secondary" onClick={goNext} disabled={page >= totalPages || loading}>
                Next →
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
