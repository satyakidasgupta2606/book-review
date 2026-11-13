import { createContext, useContext, useState, useCallback, useEffect } from "react";
import { api, setToken, clearToken, getStoredToken } from "../api/client";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [booting, setBooting] = useState(true);

  // Runs once on mount. If a token is already stored (e.g. from a previous
  // session), resolve it back into a user via GET /auth/me before deciding
  // whether to show the app or the login screen. setBooting(false) is
  // guaranteed to run in every branch — including on failure — so this
  // can never get stuck showing "Loading…" forever (the previous version's
  // bug: it computed `booting` once via useState's initializer and never
  // had a code path that updated it afterwards).
  useEffect(() => {
    let cancelled = false;

    async function rehydrate() {
      const token = getStoredToken();
      if (!token) {
        setBooting(false);
        return;
      }
      try {
        const me = await api.getMe();
        if (!cancelled) setUser(me);
      } catch {
        // Token invalid/expired — drop it so the login screen shows cleanly
        // instead of silently retrying a dead token on every request.
        clearToken();
      } finally {
        if (!cancelled) setBooting(false);
      }
    }

    rehydrate();
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (email, password) => {
    const res = await api.login(email, password);
    setToken(res.token);
    setUser({ email: res.email, display_name: res.display_name, admin: res.admin });
  }, []);

  const signup = useCallback(async (email, password, profile) => {
    const res = await api.signup(email, password, profile);
    setToken(res.token);
    setUser({ email: res.email, display_name: res.display_name, admin: res.admin });
  }, []);

  const logout = useCallback(() => {
    clearToken();
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, booting, login, signup, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
