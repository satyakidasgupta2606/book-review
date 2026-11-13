import { useEffect, useState } from "react";
import { api } from "../api/client";

export default function ProfileModal({ onClose }) {
  const [profile, setProfile] = useState(null);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [state, setState] = useState("");
  const [city, setCity] = useState("");
  const [pin, setPin] = useState("");
  const [gender, setGender] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedMsg, setSavedMsg] = useState("");

  useEffect(() => {
    load();
    function onKeyDown(e) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function load() {
    setLoading(true);
    setError("");
    try {
      const p = await api.getProfile();
      setProfile(p);
      setFirstName(p.first_name);
      setLastName(p.last_name);
      setState(p.state);
      setCity(p.city);
      setPin(p.pin);
      setGender(p.gender || "");
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleSave(e) {
    e.preventDefault();
    setError("");
    setSavedMsg("");
    if (!firstName.trim()) return setError("First name is required.");
    if (!lastName.trim()) return setError("Last name is required.");

    setSaving(true);
    try {
      const updated = await api.updateProfile(
        firstName.trim(), lastName.trim(), state.trim(), city.trim(), pin.trim(), gender
      );
      setProfile(updated);
      setSavedMsg("✅ Saved.");
    } catch (ex) {
      setError(ex.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed", inset: 0, background: "rgba(0,0,0,0.6)",
        display: "flex", alignItems: "center", justifyContent: "center",
        zIndex: 1000,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: "#0F1E2E", border: "1px solid #1E3448", borderRadius: 12,
          padding: 24, width: 630, maxWidth: "90vw", maxHeight: "85vh", overflowY: "auto",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <p className="section-title" style={{ margin: 0 }}>Profile</p>
          <button
            className="btn btn-secondary" onClick={onClose}
            style={{ padding: "4px 10px", fontSize: "0.9rem" }}
            aria-label="Close"
          >
            ✕
          </button>
        </div>

        {loading && <div className="spinner">Loading…</div>}

        {!loading && profile && (
          <form onSubmit={handleSave}>
            <label>Email</label>
            <input type="text" value={profile.email} disabled />
            <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
              Email can't be changed here — it's tied to your login identity.
            </div>

            <div style={{ height: 14 }} />
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
              <div>
                <label>First Name</label>
                <input
                  type="text" value={firstName}
                  onChange={(e) => setFirstName(e.target.value)}
                  disabled={saving}
                />
              </div>
              <div>
                <label>Last Name</label>
                <input
                  type="text" value={lastName}
                  onChange={(e) => setLastName(e.target.value)}
                  disabled={saving}
                />
              </div>
            </div>

            <div style={{ height: 10 }} />
            <label>Gender</label>
            <select value={gender} onChange={(e) => setGender(e.target.value)} disabled={saving}>
              <option value="">Prefer not to say</option>
              <option value="Female">Female</option>
              <option value="Male">Male</option>
              <option value="Other">Other</option>
            </select>

            <div style={{ height: 10 }} />
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
              <div>
                <label>State</label>
                <input
                  type="text" value={state}
                  onChange={(e) => setState(e.target.value)}
                  disabled={saving}
                />
              </div>
              <div>
                <label>City</label>
                <input
                  type="text" value={city}
                  onChange={(e) => setCity(e.target.value)}
                  disabled={saving}
                />
              </div>
              <div>
                <label>PIN</label>
                <input
                  type="text" value={pin}
                  onChange={(e) => setPin(e.target.value)}
                  disabled={saving}
                />
              </div>
            </div>

            {error && <div className="embed-status-error" style={{ marginTop: 14 }}>⚠️ {error}</div>}
            {savedMsg && <div className="embed-status-ok" style={{ marginTop: 14 }}>{savedMsg}</div>}

            <button className="btn" style={{ marginTop: 18 }} type="submit" disabled={saving}>
              {saving ? "Saving…" : "💾 Save Changes"}
            </button>
          </form>
        )}

        {!loading && !profile && error && (
          <div className="embed-status-error">⚠️ {error}</div>
        )}
      </div>
    </div>
  );
}
