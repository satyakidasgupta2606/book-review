import { useEffect, useState } from "react";
import { api } from "../api/client";

export default function ProfilePage() {
  const [email, setEmail] = useState("");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [state, setState] = useState("");
  const [city, setCity] = useState("");
  const [pin, setPin] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedMsg, setSavedMsg] = useState("");

  useEffect(() => {
    load();
  }, []);

  async function load() {
    setLoading(true);
    setError("");
    try {
      const p = await api.getProfile();
      setEmail(p.email);
      setFirstName(p.first_name);
      setLastName(p.last_name);
      setState(p.state);
      setCity(p.city);
      setPin(p.pin);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    setSavedMsg("");
    if (!firstName.trim()) return setError("First name is required.");
    if (!lastName.trim()) return setError("Last name is required.");

    setSaving(true);
    try {
      const updated = await api.updateProfile(
        firstName.trim(), lastName.trim(), state.trim(), city.trim(), pin.trim()
      );
      setFirstName(updated.first_name);
      setLastName(updated.last_name);
      setState(updated.state);
      setCity(updated.city);
      setPin(updated.pin);
      setSavedMsg("✅ Profile updated.");
    } catch (ex) {
      setError(ex.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div>
      <p className="section-title">Profile</p>

      {loading && <div className="spinner" style={{ marginTop: 12 }}>Loading…</div>}

      {!loading && (
        <form onSubmit={handleSubmit}>
          <label>Email</label>
          <input type="text" value={email} disabled />
          <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
            Email can't be changed here — it's tied to your login identity.
          </div>

          <div style={{ height: 14 }} />
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <div>
              <label>First Name</label>
              <input
                type="text"
                value={firstName}
                onChange={(e) => setFirstName(e.target.value)}
                disabled={saving}
              />
            </div>
            <div>
              <label>Last Name</label>
              <input
                type="text"
                value={lastName}
                onChange={(e) => setLastName(e.target.value)}
                disabled={saving}
              />
            </div>
          </div>

          <div style={{ height: 10 }} />
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
            <div>
              <label>State</label>
              <input
                type="text"
                value={state}
                onChange={(e) => setState(e.target.value)}
                disabled={saving}
              />
            </div>
            <div>
              <label>City</label>
              <input
                type="text"
                value={city}
                onChange={(e) => setCity(e.target.value)}
                disabled={saving}
              />
            </div>
            <div>
              <label>PIN</label>
              <input
                type="text"
                value={pin}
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
    </div>
  );
}
