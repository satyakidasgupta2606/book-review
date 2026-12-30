import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useAuth } from "../context/AuthContext";

const TYPE_BADGE = {
  model: { label: "Model", bg: "#16324A", fg: "#7DB7F0" },
  embed: { label: "Embed", bg: "#1F3B2D", fg: "#6FD1A0" },
  rank:  { label: "Rank",  bg: "#41301A", fg: "#F5B35B" },
  tts:   { label: "Voice", bg: "#3A2147", fg: "#D59CF5" },
  read_pages: { label: "Read pages", bg: "#3B2A1E", fg: "#F0A46B" },
};

const cell = { padding: "8px 10px", verticalAlign: "top", borderBottom: "1px solid #1E3448" };
const head = { ...cell, color: "#7A8FA6", fontSize: "0.68rem", fontWeight: 700, textAlign: "left" };

// Same rounding as the backend (billing.topup_breakdown): GST is charged on amount + service charge.
// Everything on this page is shown in US$ except the Pay button, which is what Razorpay charges in ₹.
function breakdown(amount, servicePct, gstPct, rate) {
  const a = Math.round(amount * 100) / 100;
  const service = Math.round(a * servicePct) / 100;
  const gst = Math.round((a + service) * gstPct) / 100;
  const total = Math.round((a + service + gst) * 100) / 100;
  return { a, service, gst, total, inr: Math.round(total * rate * 100) / 100 };
}

const fmtUsd = (n) => `$${Number(n || 0).toFixed(2)}`;
const fmtInr = (n) => `₹${Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export default function PaymentPage({ selectedModel, rerankModel, onPaymentComplete }) {
  const { user } = useAuth();
  const [catalog, setCatalog] = useState(null);
  const [balance, setBalance] = useState(null);
  const [amount, setAmount] = useState("5");
  const [history, setHistory] = useState([]);
  const [expandedPaymentId, setExpandedPaymentId] = useState(null);
  const [loading, setLoading] = useState(true);
  const [paying, setPaying] = useState(false);
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  useEffect(() => {
    init();
  }, []);

  async function init() {
    setLoading(true);
    try {
      setCatalog(await api.getBillingCatalog());
      await Promise.all([refreshBalance(), refreshHistory()]);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }

  async function refreshBalance() {
    try {
      setBalance(await api.getBalance());
    } catch {
      setBalance(null);
    }
  }

  async function refreshHistory() {
    try {
      setHistory(await api.getPaymentHistory());
    } catch {
      /* non-fatal */
    }
  }

  const servicePct = catalog?.service_charge_pct ?? 0;
  const gstPct = catalog?.gst_pct ?? 0;
  const rate = catalog?.usd_to_inr_rate ?? 0;
  const amountNum = parseFloat(amount) || 0;
  const b = breakdown(amountNum, servicePct, gstPct, rate);

  // "Now" column: which rows the current sidebar settings are actually using.
  function nowText(row) {
    if (row.type === "model") return row.model_id === selectedModel ? "✓ selected" : "";
    if (row.type === "embed") return "✓ in use";
    if (row.type === "tts") return "🎙️ Teacher voice";
    if (row.type === "read_pages") return "🖨️ Read pages";
    return row.rerank_key && row.rerank_key === rerankModel ? "✓ in use" : "";
  }

  async function pay() {
    setError("");
    setSuccessMsg("");
    if (!(amountNum > 0)) return setError("Please enter an amount greater than 0.");
    if (typeof window.Razorpay === "undefined") {
      return setError("Payment widget failed to load — check your internet connection and reload the page.");
    }

    setPaying(true);
    let order;
    try {
      order = await api.createCheckout(amountNum);
    } catch (ex) {
      setError(ex.message);
      setPaying(false);
      return;
    }

    const rzp = new window.Razorpay({
      key: order.key_id,
      amount: order.amount_paise,
      currency: order.currency,
      name: "Book Review Analysis",
      description: "Balance top-up",
      order_id: order.order_id,
      prefill: { email: user?.email },
      theme: { color: "#FF6B00" },
      handler: async (response) => {
        try {
          const record = await api.verifyPayment(
            response.razorpay_order_id,
            response.razorpay_payment_id,
            response.razorpay_signature
          );
          setSuccessMsg(`✅ Payment confirmed — ${fmtUsd(record.amount_paid_usd)} added to your balance.`);
          await Promise.all([refreshHistory(), refreshBalance()]);
          // Tells App.jsx to bump balanceRefreshKey so the Sidebar's separate balance fetch refreshes too.
          onPaymentComplete?.();
        } catch (ex) {
          setError(`Payment verification failed: ${ex.message}`);
        } finally {
          setPaying(false);
        }
      },
      modal: {
        ondismiss: () => setPaying(false),
      },
    });

    rzp.on("payment.failed", (resp) => {
      setError(`Payment failed: ${resp.error?.description || "unknown error"}`);
      setPaying(false);
    });

    rzp.open();
  }


  return (
    <div>
      <p className="section-title">Payment</p>

      {loading && <div className="spinner">Loading…</div>}
      {successMsg && <div className="embed-status-ok">{successMsg}</div>}
      {error && <div className="embed-status-error">⚠️ {error}</div>}

      {!loading && catalog && (
        <>
          <div className="token-panel" style={{ marginTop: 6 }}>
            💳 Your balance:{" "}
            <b style={{ fontSize: "1.05rem", color: balance?.has_balance ? "#4ADE80" : "#F87171" }}>
              {fmtUsd(balance?.balance_usd)}
            </b>
            <span style={{ fontSize: "0.72rem", color: "#7A8FA6", marginLeft: 8 }}>
              — one balance for every model, embedding and reranker
            </span>
            {balance && !balance.has_balance && (
              <div style={{ fontSize: "0.78rem", color: "#F87171", marginTop: 4 }}>
                Your balance is empty — top up below to keep querying.
              </div>
            )}
          </div>

          <div className="book-card" style={{ marginTop: 14, padding: "14px 16px" }}>
            <div style={{ fontSize: "0.72rem", letterSpacing: 1, color: "#7A8FA6", fontWeight: 700, marginBottom: 8 }}>
              WHAT EACH AI STEP COSTS
            </div>
            <div style={{ fontSize: "0.76rem", color: "#7A8FA6", marginBottom: 10, lineHeight: 1.5 }}>
              Every Query Reviews question is charged for the chat <b>Model</b>, the <b>Embedding</b> of your question
              used to search the books, and the <b>Ranking</b> of the passages found. Free ones aren&apos;t counted.
              Prices below are the actual prices, deducted from your balance as you use them; the service charge (
              {servicePct}%) and GST ({gstPct}%) are added only when you top up.
            </div>
            <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.76rem" }}>
                <thead>
                  <tr>
                    <th style={head}>Type</th>
                    <th style={head}>Name</th>
                    <th style={head}>Price (actual)</th>
                    <th style={head}>Can you choose it?</th>
                    <th style={head}>Now</th>
                  </tr>
                </thead>
                <tbody>
                  {catalog.rows.map((row, i) => {
                    const badge = TYPE_BADGE[row.type] || TYPE_BADGE.model;
                    const now = nowText(row);
                    return (
                      <tr key={`${row.type}-${row.model_id || row.name}-${i}`}
                          style={now ? { background: "rgba(74,222,128,0.07)" } : undefined}>
                        <td style={cell}>
                          <span style={{ background: badge.bg, color: badge.fg, borderRadius: 4, padding: "2px 7px",
                                         fontSize: "0.66rem", fontWeight: 700 }}>{badge.label}</span>
                        </td>
                        <td style={cell}>{row.name}</td>
                        <td style={{ ...cell, color: row.free ? "#4ADE80" : undefined }}>{row.price_text}</td>
                        <td style={{ ...cell, color: "#7A8FA6" }}>{row.choosable}</td>
                        <td style={{ ...cell, color: "#4ADE80", fontWeight: 600, whiteSpace: "nowrap" }}>{now}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="book-card" style={{ marginTop: 14, padding: "14px 16px" }}>
            <div style={{ fontSize: "0.72rem", letterSpacing: 1, color: "#7A8FA6", fontWeight: 700, marginBottom: 8 }}>
              TOP UP (US$)
            </div>
            <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} />

            {[
              ["Added to your balance", b.a],
              [`Service charge (${servicePct}%)`, b.service],
              [`GST (${gstPct}%, on amount + service charge)`, b.gst],
            ].map(([label, val]) => (
              <div key={label} style={{ display: "flex", justifyContent: "space-between", fontSize: "0.82rem",
                                        padding: "8px 0", borderBottom: "1px solid #1E3448" }}>
                <span style={{ color: "#7A8FA6" }}>{label}</span><span>{fmtUsd(val)}</span>
              </div>
            ))}
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.9rem", fontWeight: 700,
                          padding: "8px 0" }}>
              <span>Total</span><span>{fmtUsd(b.total)}</span>
            </div>
            <div style={{ fontSize: "0.7rem", color: "#7A8FA6" }}>
              Charged in Indian Rupees: <b>{fmtInr(b.inr)}</b> at ₹{rate} per US$. Pay by UPI, card, net banking or wallet.
            </div>
          </div>

          <button className="btn" style={{ marginTop: 12 }} onClick={pay} disabled={paying || !(amountNum > 0)}>
            {paying ? "Opening checkout…" : `💳 Pay ${fmtInr(b.inr)}`}
          </button>

          <div className="md-divider" />
          <p className="section-title">Payment History</p>
          {history.length === 0 ? (
            <div style={{ fontSize: "0.82rem", color: "#7A8FA6" }}>No payments yet.</div>
          ) : (
            history.map((p) => {
              const isOpen = expandedPaymentId === p.id;
              const legacy = !!p.migrated_to_wallet;   // paid before the single balance
              return (
                <div className="book-card" key={p.id} style={{ padding: 0, overflow: "hidden" }}>
                  <div
                    onClick={() => setExpandedPaymentId(isOpen ? null : p.id)}
                    style={{
                      display: "flex", justifyContent: "space-between", alignItems: "center",
                      fontSize: "0.85rem", padding: "10px 14px", cursor: "pointer",
                    }}
                  >
                    <span>
                      <span style={{ color: "#7A8FA6", marginRight: 8 }}>{isOpen ? "▾" : "▸"}</span>
                      <b>Balance top-up</b>
                      <span style={{ color: "#7A8FA6", marginLeft: 10, fontSize: "0.78rem" }}>
                        {fmtUsd(p.total_charged_usd)}
                      </span>
                    </span>
                    <span style={{ color: p.status === "credited" ? "#4ADE80" : "#7A8FA6", fontWeight: 600 }}>
                      {p.status === "credited" ? "● Added to balance"
                        : legacy ? "○ Moved to balance" : "○ Closed"}
                    </span>
                  </div>

                  {isOpen && (
                    <div style={{ padding: "0 14px 14px", borderTop: "1px solid #1E3448" }}>
                      <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 10 }}>
                        {p.created_at?.slice(0, 19).replace("T", " ")} UTC
                      </div>
                      <div style={{ fontSize: "0.78rem", color: "#C8B89A", marginTop: 4 }}>
                        Added {fmtUsd(p.amount_paid_usd)} + Service Charge {fmtUsd(p.service_charge_usd)}
                        + GST {fmtUsd(p.gst_amount_usd)} = {fmtUsd(p.total_charged_usd)}
                      </div>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </>
      )}
    </div>
  );
}
