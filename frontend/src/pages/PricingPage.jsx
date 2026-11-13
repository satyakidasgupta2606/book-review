import { useEffect, useState } from "react";
import { api } from "../api/client";

const DEFAULT_FIELDS = { price_usd: "0.20", token_limit: "1000000", gst_pct: "18", profit_pct: "30" };

export default function PricingPage() {
  const [models, setModels] = useState([]);       // full pricing rows from Firestore
  const [modelId, setModelId] = useState("");      // currently selected model in the dropdown
  const [fields, setFields] = useState(DEFAULT_FIELDS);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedMsg, setSavedMsg] = useState("");

  const [showAddForm, setShowAddForm] = useState(false);
  const [newModelId, setNewModelId] = useState("");
  const [newDisplayName, setNewDisplayName] = useState("");
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    const m = models.find((x) => x.model_id === modelId);
    if (m) {
      setFields({
        price_usd: String(m.price_usd),
        token_limit: String(m.token_limit),
        gst_pct: String(m.gst_pct),
        profit_pct: String(m.profit_pct),
      });
    }
  }, [modelId, models]);

  async function load() {
    setLoading(true);
    setError("");
    try {
      const rows = await api.getPricing();
      setModels(rows);
      if (rows.length && !rows.some((r) => r.model_id === modelId)) {
        setModelId(rows[0].model_id);
      }
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }

  function setField(key, value) {
    setFields((prev) => ({ ...prev, [key]: value }));
  }

  async function save() {
    setSavedMsg("");
    setError("");
    const price_usd = parseFloat(fields.price_usd);
    const token_limit = parseInt(fields.token_limit, 10);
    const gst_pct = parseFloat(fields.gst_pct);
    const profit_pct = parseFloat(fields.profit_pct);
    if (!(price_usd > 0)) return setError("Price must be greater than 0.");
    if (!(token_limit > 0)) return setError("Token limit must be greater than 0.");
    if (!(gst_pct >= 0)) return setError("GST % cannot be negative.");
    if (!(profit_pct >= 0)) return setError("Profit % cannot be negative.");

    const current = models.find((m) => m.model_id === modelId);
    setSaving(true);
    try {
      await api.upsertPricing(modelId, price_usd, token_limit, gst_pct, profit_pct, current?.display_name || "");
      setSavedMsg(`Saved pricing for ${current?.display_name || modelId}.`);
      await load();
    } catch (ex) {
      setError(ex.message);
    } finally {
      setSaving(false);
    }
  }

  async function addModel() {
    setError("");
    if (!newModelId.trim()) return setError("Model name is required.");
    setAdding(true);
    try {
      await api.upsertPricing(
        newModelId.trim(),
        parseFloat(DEFAULT_FIELDS.price_usd),
        parseInt(DEFAULT_FIELDS.token_limit, 10),
        parseFloat(DEFAULT_FIELDS.gst_pct),
        parseFloat(DEFAULT_FIELDS.profit_pct),
        newDisplayName.trim()
      );
      setModelId(newModelId.trim());
      setNewModelId("");
      setNewDisplayName("");
      setShowAddForm(false);
      setSavedMsg(`Added ${newDisplayName.trim() || newModelId.trim()} — adjust its pricing below and Save.`);
      await load();
    } catch (ex) {
      setError(ex.message);
    } finally {
      setAdding(false);
    }
  }

  const selected = models.find((m) => m.model_id === modelId);

  return (
    <div>
      <p className="section-title">Model Pricing</p>
      <div className="embed-status-warn" style={{ marginBottom: 14 }}>
        📌 <b>Price</b> is your cost basis in US$ per <b>Token Limit</b> tokens (e.g. Gemini's own per-1M-token
        rate). <b>Profit %</b> is applied as a markup on top of Price. <b>GST %</b> is shown to users at checkout
        as a separate line item. Models are stored in Firestore — add new ones below, nothing is hardcoded.
      </div>

      {loading && <div className="spinner">Loading…</div>}
      {error && <div className="embed-status-error">⚠️ {error}</div>}
      {savedMsg && <div className="embed-status-ok">✅ {savedMsg}</div>}

      {!loading && (
        <div className="book-card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <div style={{ flex: 1 }}>
              <label>Model</label>
              {models.length === 0 ? (
                <div style={{ fontSize: "0.82rem", color: "#7A8FA6" }}>No models yet — add one below.</div>
              ) : (
                <select value={modelId} onChange={(e) => setModelId(e.target.value)}>
                  {models.map((m) => (
                    <option key={m.model_id} value={m.model_id}>
                      {m.display_name || m.model_id}
                    </option>
                  ))}
                </select>
              )}
            </div>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ marginLeft: 12, alignSelf: "flex-end" }}
              onClick={() => setShowAddForm((s) => !s)}
            >
              {showAddForm ? "Cancel" : "+ Add New Model"}
            </button>
          </div>

          {showAddForm && (
            <div style={{ background: "#0A1520", border: "1px solid #1E3448", borderRadius: 8, padding: 12, marginBottom: 14 }}>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                <div>
                  <label>Model ID (technical)</label>
                  <input
                    type="text"
                    placeholder="google_genai:gemini-2.5-flash-lite"
                    value={newModelId}
                    onChange={(e) => setNewModelId(e.target.value)}
                  />
                </div>
                <div>
                  <label>Display Name</label>
                  <input
                    type="text"
                    placeholder="Gemini 2.5 Flash Lite"
                    value={newDisplayName}
                    onChange={(e) => setNewDisplayName(e.target.value)}
                  />
                </div>
              </div>
              <button className="btn" style={{ marginTop: 10 }} onClick={addModel} disabled={adding}>
                {adding ? "Adding…" : "Add Model"}
              </button>
            </div>
          )}

          {selected && (
            <>
              <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginBottom: 10 }}>{selected.model_id}</div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr 1fr", gap: 12 }}>
                <div>
                  <label>Price (US$)</label>
                  <input
                    type="number" step="0.0001" min="0"
                    value={fields.price_usd}
                    onChange={(e) => setField("price_usd", e.target.value)}
                  />
                </div>
                <div>
                  <label>Token Limit</label>
                  <input
                    type="number" step="1" min="1"
                    value={fields.token_limit}
                    onChange={(e) => setField("token_limit", e.target.value)}
                  />
                </div>
                <div>
                  <label>GST %</label>
                  <input
                    type="number" step="0.01" min="0"
                    value={fields.gst_pct}
                    onChange={(e) => setField("gst_pct", e.target.value)}
                  />
                </div>
                <div>
                  <label>Profit %</label>
                  <input
                    type="number" step="0.01" min="0"
                    value={fields.profit_pct}
                    onChange={(e) => setField("profit_pct", e.target.value)}
                  />
                </div>
              </div>

              <button className="btn" style={{ marginTop: 12 }} onClick={save} disabled={saving}>
                {saving ? "Saving…" : "💾 Save"}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}
