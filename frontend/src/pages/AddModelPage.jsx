import { useState } from "react";
import { api } from "../api/client";

const DEFAULTS = {
};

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

export default function AddModelPage({ onModelsChanged }) {
  const [modelType, setModelType] = useState("model");
  const [billing, setBilling] = useState("token");   // Rank only: "token" | "search"
  const [reasoning, setReasoning] = useState("");     // Model only: "yes" | "no"
  const [modelId, setModelId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [pricingSchedule, setPricingSchedule] = useState([emptyPricingRow()]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedMsg, setSavedMsg] = useState("");

  function resetForm() {
    setModelType("model");
    setBilling("token");
    setReasoning("");
    setModelId("");
    setDisplayName("");
    setPricingSchedule([emptyPricingRow()]);
  }

  function updatePricingRow(i, field, value) {
    setPricingSchedule((rows) => rows.map((r, idx) => (idx === i ? { ...r, [field]: value } : r)));
  }
  function addPricingRow() {
    setPricingSchedule((rows) => [...rows, emptyPricingRow()]);
  }
  function removePricingRow(i) {
    setPricingSchedule((rows) => (rows.length === 1 ? rows : rows.filter((_, idx) => idx !== i)));
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    setSavedMsg("");

    if (!modelId.trim()) return setError("Model Id is required.");
    if ((modelType === "model" || modelType === "read_pages") && !reasoning) return setError("Choose Reasoning Model: Yes or No.");
    if (modelType === "rank" && !/^(cohere|google_genai):/i.test(modelId.trim())) {
      return setError("A Rank entry's Model Id must start with cohere: or google_genai:.");
    }
    if (modelType === "tts" && !/^google_genai:/i.test(modelId.trim())) {
      return setError("A Voice (TTS) entry's Model Id must start with google_genai:.");
    }
    if (modelType === "read_pages" && !/^(google_genai|openai):/i.test(modelId.trim())) {
      return setError("A Read Pages entry's Model Id must start with google_genai: or openai: (a model that reads images).");
    }
    const perSearch = modelType === "rank" && billing === "search";
    if (!displayName.trim()) return setError("Display Name is required.");

    const today = todayIso();
    const minFuture = minFutureDate();
    const parsedPricing = [];
    let hasCurrentlyEffective = false;
    for (let i = 0; i < pricingSchedule.length; i++) {
      const r = pricingSchedule[i];
      const inPrice = parseFloat(r.input_price_usd);
      const inLimit = parseInt(r.input_token_limit, 10);
      // Per-search billing has no output side: only a price and the number of searches it covers.
      const outPrice = perSearch ? 0 : parseFloat(r.output_price_usd);
      const outLimit = perSearch ? 1 : parseInt(r.output_token_limit, 10);
      // Embed has no output side and a free Rank entry costs nothing, so 0 is allowed there.
      const strict = modelType === "model";
      if (strict ? !(inPrice > 0) : !(inPrice >= 0)) return setError(`Pricing row ${i + 1}: Input Token Price must be ${strict ? "greater than 0" : "0 or more"}.`);
      if (!(inLimit > 0)) return setError(`Pricing row ${i + 1}: Input Token Limit must be greater than 0.`);
      if (strict ? !(outPrice > 0) : !(outPrice >= 0)) return setError(`Pricing row ${i + 1}: Output Token Price must be ${strict ? "greater than 0" : "0 or more"}.`);
      if (!(outLimit > 0)) return setError(`Pricing row ${i + 1}: Output Token Limit must be greater than 0.`);
      if (!r.effective_date) return setError(`Pricing row ${i + 1}: Effective Date is required.`);
      if (r.effective_date <= today) {
        hasCurrentlyEffective = true;
      } else if (r.effective_date < minFuture) {
        return setError(`Pricing row ${i + 1}: a future rate change must be at least 2 days from today (on or after ${minFuture}).`);
      }
      parsedPricing.push({
        input_price_usd: inPrice, input_token_limit: inLimit,
        output_price_usd: outPrice, output_token_limit: outLimit,
        effective_date: r.effective_date,
      });
    }
    if (!hasCurrentlyEffective) {
      return setError("At least one pricing row must be dated today or earlier — every row is in the future.");
    }

    setSaving(true);
    try {
      await api.upsertPricing(
        modelId.trim(), parsedPricing, displayName.trim(), modelType,
        modelType === "rank" ? billing : "token",
        (modelType === "model" || modelType === "read_pages") ? reasoning === "yes" : null,
        true   // create: refuse if this Model Id already exists with this Model Type
      );
      setSavedMsg(`Added "${displayName.trim()}".`);
      resetForm();
      onModelsChanged?.();
    } catch (ex) {
      setError(ex.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div>
      <p className="section-title">Add Model</p>
      <div className="embed-status-warn" style={{ marginBottom: 14 }}>
        📌 <b>Model Id</b> is the technical identifier used to actually call the LLM — the exact string
        passed to init_chat_model().
        <b> Pricing Schedule</b> — one or more dated rate entries; whichever has the latest Effective Date
        that's already arrived is the one currently used (providers often announce rate changes in
        advance — line them up here the same way). At least one row must be dated today or earlier.
      </div>

      {error && <div className="embed-status-error" style={{ marginBottom: 10 }}>⚠️ {error}</div>}
      {savedMsg && <div className="embed-status-ok" style={{ marginBottom: 10 }}>✅ {savedMsg}</div>}

      <form onSubmit={handleSubmit}>
        <label>Model Type</label>
        <select value={modelType} onChange={(e) => setModelType(e.target.value)} disabled={saving}>
          <option value="model">Model</option>
          <option value="embed">Embed</option>
          <option value="rank">Rank</option>
          <option value="tts">Voice (TTS)</option>
          <option value="read_pages">Read Pages</option>
        </select>
        {(modelType === "model" || modelType === "read_pages") && (
          <div style={{ marginTop: 10 }}>
        <label>Reasoning Model *</label>
        <select value={reasoning} onChange={(e) => setReasoning(e.target.value)} disabled={saving}>
          <option value="">— choose —</option>
          <option value="yes">Yes</option>
          <option value="no">No</option>
        </select>
        <div style={{ fontSize: "0.74rem", color: "#7A8FA6", marginTop: 4 }}>
          {modelType === "read_pages"
            ? <>Yes if the model thinks before answering (e.g. Gemini 2.5 / 3, OpenAI gpt-5 and o-series).
                Yes lets you give it thinking levels under Masters → Thinking Levels, and choose one in Add Book's
                “Thinking for reading” (Low when none is chosen); No sends no thinking setting.</>
            : <>Yes if the model thinks before answering (e.g. Gemini 3.x, OpenAI gpt-5 / o-series, Claude with
                thinking). Yes enables the Thinking dropdowns and the 🧠 Reasoning button for this model; No sends
                no thinking setting.</>}
        </div>
          </div>
        )}
        {modelType === "tts" && (
          <div style={{ fontSize: "0.74rem", color: "#7A8FA6", marginTop: 4 }}>
            The voice used by 🎙️ Teacher on saved queries. Model Id must start with <b>google_genai:</b>
            {" "}(e.g. google_genai:gemini-3.8-flash-lite-tts). Output price is per audio token
            (25 audio tokens = 1 second), e.g. Input 0.50 per 1,000,000 and Output 6.00 per 1,000,000.
          </div>
        )}
        {modelType === "read_pages" && (
          <div style={{ fontSize: "0.74rem", color: "#7A8FA6", marginTop: 4 }}>
            Reads PDF pages that are images (scanned or photographed pages, handwritten notes) or whose
            text is garbled, when you click 🖨️ Read pages in Book Details or choose it in Add Book: writes
            out their text, keeps Hindi and other Indian languages in their own script with an English
            translation, and describes photos and charts. Each page is read once per model. Model Id must
            start with <b>google_genai:</b> or <b>openai:</b> and name a model that reads images
            (e.g. google_genai:gemini-3.5-flash-lite). Charged per token, like a chat model.
          </div>
        )}
        {modelType === "embed" && (
          <div style={{ fontSize: "0.74rem", color: "#7A8FA6", marginTop: 4 }}>
            Sets the price charged for embedding each question. Output price can be 0.
          </div>
        )}
        {modelType === "rank" && (
          <>
            <div style={{ fontSize: "0.74rem", color: "#7A8FA6", marginTop: 4 }}>
              A reranker: listed in “Rank passages with” in the sidebar settings. Not a chat model.
            Model Id must start with <b>cohere:</b> (e.g. cohere:rerank-v3.5) or <b>google_genai:</b>
            (Gemini grades the passages).
            </div>
            <div style={{ height: 10 }} />
            <label>Billing</label>
            <select value={billing} onChange={(e) => setBilling(e.target.value)} disabled={saving}>
              <option value="token">Per token (e.g. Gemini grading the passages)</option>
              <option value="search">Per search (e.g. Cohere Rerank — $1 per 1,000 searches)</option>
            </select>
          </>
        )}

        <div style={{ height: 10 }} />
        <label>Model Id</label>
        <input
          type="text"
          placeholder={modelType === "rank" ? "cohere:rerank-v3.5" : modelType === "tts" ? "google_genai:gemini-3.8-flash-lite-tts" : modelType === "read_pages" ? "google_genai:gemini-3.5-flash-lite" : "provider:model-name"}
          value={modelId}
          onChange={(e) => setModelId(e.target.value)}
          disabled={saving}
        />

        <div style={{ height: 10 }} />
        <label>Display Name</label>
        <input
          type="text"
          placeholder={modelType === "rank" ? "Cohere Rerank 3.5" : modelType === "tts" ? "Gemini 3.8 Flash-Lite TTS" : modelType === "embed" ? "Gemini Embedding 2" : modelType === "read_pages" ? "Gemini 3.5 Flash Lite (pages)" : "Gemini 3.5 Flash Lite"}
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
          disabled={saving}
        />

        <div style={{ height: 16 }} />
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <label style={{ margin: 0 }}>Pricing Schedule</label>
          <button type="button" className="btn btn-secondary" onClick={addPricingRow} disabled={saving} style={{ padding: "4px 12px", fontSize: "0.8rem" }}>
            + Add Line Item
          </button>
        </div>

        {pricingSchedule.map((row, i) => (
          <div key={i} style={{ display: "grid", gridTemplateColumns: (modelType === "rank" && billing === "search") ? "1fr 1fr 1.1fr auto" : "1fr 1fr 1fr 1fr 1.1fr auto", gap: 8, marginTop: 8, alignItems: "end" }}>
            <div>
              {i === 0 && <label style={{ fontSize: "0.72rem" }}>{(modelType === "rank" && billing === "search") ? "Price (US$)" : "Input Price (US$)"}</label>}
              <input
                type="number" step="0.0001" min="0" placeholder="0.10"
                value={row.input_price_usd}
                onChange={(e) => updatePricingRow(i, "input_price_usd", e.target.value)}
                disabled={saving}
              />
            </div>
            <div>
              {i === 0 && <label style={{ fontSize: "0.72rem" }}>{(modelType === "rank" && billing === "search") ? "Per searches" : "Input Token Limit"}</label>}
              <input
                type="number" step="1" min="1" placeholder="1000000"
                value={row.input_token_limit}
                onChange={(e) => updatePricingRow(i, "input_token_limit", e.target.value)}
                disabled={saving}
              />
            </div>
            {!(modelType === "rank" && billing === "search") && (<>
            <div>
              {i === 0 && <label style={{ fontSize: "0.72rem" }}>Output Price (US$)</label>}
              <input
                type="number" step="0.0001" min="0" placeholder="0.40"
                value={row.output_price_usd}
                onChange={(e) => updatePricingRow(i, "output_price_usd", e.target.value)}
                disabled={saving}
              />
            </div>
            <div>
              {i === 0 && <label style={{ fontSize: "0.72rem" }}>Output Token Limit</label>}
              <input
                type="number" step="1" min="1" placeholder="1000000"
                value={row.output_token_limit}
                onChange={(e) => updatePricingRow(i, "output_token_limit", e.target.value)}
                disabled={saving}
              />
            </div>
            </>)}
            <div>
              {i === 0 && <label style={{ fontSize: "0.72rem" }}>Effective Date</label>}
              <input
                type="date"
                value={row.effective_date}
                onChange={(e) => updatePricingRow(i, "effective_date", e.target.value)}
                disabled={saving}
              />
            </div>
            <button
              type="button" className="btn btn-secondary" onClick={() => removePricingRow(i)}
              disabled={saving || pricingSchedule.length === 1}
              style={{ padding: "8px 10px", color: "#F87171" }}
              title="Remove this row"
            >
              ✕
            </button>
          </div>
        ))}

        <button className="btn" style={{ marginTop: 18 }} type="submit" disabled={saving}>
          {saving ? "Adding…" : "➕ Add Model"}
        </button>
      </form>
    </div>
  );
}
