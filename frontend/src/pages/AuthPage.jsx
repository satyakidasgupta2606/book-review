import { useState } from "react";
import { useAuth } from "../context/AuthContext";

export default function AuthPage() {
  const { login, signup } = useAuth();
  const [tab, setTab] = useState("login");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [liEmail, setLiEmail] = useState("");
  const [liPassword, setLiPassword] = useState("");

  const [suFirstName, setSuFirstName] = useState("");
  const [suLastName, setSuLastName] = useState("");
  const [suEmail, setSuEmail] = useState("");
  const [suState, setSuState] = useState("");
  const [suCity, setSuCity] = useState("");
  const [suPin, setSuPin] = useState("");
  const [suPassword, setSuPassword] = useState("");
  const [suConfirm, setSuConfirm] = useState("");

  async function doLogin(e) {
    e.preventDefault();
    setError("");
    if (!liEmail.trim()) return setError("Please enter your email.");
    if (!liPassword) return setError("Please enter your password.");
    setBusy(true);
    try {
      await login(liEmail.trim(), liPassword);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setBusy(false);
    }
  }

  async function doSignup(e) {
    e.preventDefault();
    setError("");
    if (!suFirstName.trim()) return setError("Please enter your first name.");
    if (!suLastName.trim()) return setError("Please enter your last name.");
    if (!suEmail.trim()) return setError("Please enter your email.");
    if (!suState.trim()) return setError("Please enter your state.");
    if (!suCity.trim()) return setError("Please enter your city.");
    if (!suPin.trim()) return setError("Please enter your PIN code.");
    if (suPassword.length < 6) return setError("Password must be at least 6 characters.");
    if (suPassword !== suConfirm) return setError("Passwords do not match.");
    setBusy(true);
    try {
      await signup(suEmail.trim(), suPassword, {
        first_name: suFirstName.trim(),
        last_name: suLastName.trim(),
        state: suState.trim(),
        city: suCity.trim(),
        pin: suPin.trim(),
      });
    } catch (ex) {
      setError(ex.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-container" style={{ maxWidth: tab === "signup" ? 480 : 420 }}>
      <div className="auth-title">📚 Book Review Analysis</div>
      <div className="auth-subtitle">Sign in to explore the book reviews</div>

      <div className="tabs" style={{ marginBottom: 20 }}>
        <button className={`tab ${tab === "login" ? "active" : ""}`} onClick={() => { setTab("login"); setError(""); }}>
          Login
        </button>
        <button className={`tab ${tab === "signup" ? "active" : ""}`} onClick={() => { setTab("signup"); setError(""); }}>
          Sign Up
        </button>
      </div>

      {tab === "login" ? (
        <form onSubmit={doLogin}>
          <label>Email</label>
          <input type="email" placeholder="you@example.com" value={liEmail} onChange={(e) => setLiEmail(e.target.value)} />
          <div style={{ height: 10 }} />
          <label>Password</label>
          <input type="password" placeholder="••••••••" value={liPassword} onChange={(e) => setLiPassword(e.target.value)} />
          <div style={{ height: 14 }} />
          <button className="btn btn-block" type="submit" disabled={busy}>
            {busy ? "Logging in…" : "Login"}
          </button>
        </form>
      ) : (
        <form onSubmit={doSignup}>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <label>First Name</label>
              <input type="text" placeholder="Jane" value={suFirstName} onChange={(e) => setSuFirstName(e.target.value)} />
            </div>
            <div>
              <label>Last Name</label>
              <input type="text" placeholder="Doe" value={suLastName} onChange={(e) => setSuLastName(e.target.value)} />
            </div>
          </div>

          <div style={{ height: 10 }} />
          <label>Email</label>
          <input type="email" placeholder="you@example.com" value={suEmail} onChange={(e) => setSuEmail(e.target.value)} />

          <div style={{ height: 10 }} />
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <label>State</label>
              <input type="text" placeholder="West Bengal" value={suState} onChange={(e) => setSuState(e.target.value)} />
            </div>
            <div>
              <label>City</label>
              <input type="text" placeholder="Kolkata" value={suCity} onChange={(e) => setSuCity(e.target.value)} />
            </div>
          </div>

          <div style={{ height: 10 }} />
          <label>PIN Code</label>
          <input type="text" placeholder="700001" value={suPin} onChange={(e) => setSuPin(e.target.value)} />

          <div style={{ height: 10 }} />
          <label>Password</label>
          <input type="password" placeholder="Min 6 chars" value={suPassword} onChange={(e) => setSuPassword(e.target.value)} />
          <div style={{ height: 10 }} />
          <label>Confirm Password</label>
          <input type="password" placeholder="Re-enter" value={suConfirm} onChange={(e) => setSuConfirm(e.target.value)} />
          <div style={{ height: 14 }} />
          <button className="btn btn-block" type="submit" disabled={busy}>
            {busy ? "Creating account…" : "Create Account"}
          </button>
        </form>
      )}

      {error && <div className="auth-error">{error}</div>}
    </div>
  );
}
