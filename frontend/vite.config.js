import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // strictPort: true makes Vite FAIL LOUDLY if 5175 is already taken
  // (e.g. by another app like Homeo-react) instead of silently falling
  // back to 5176/5177/etc. — a silent fallback here is exactly what
  // caused the CORS "Failed to fetch" confusion earlier: the frontend
  // would load fine from the wrong port, and only the network requests
  // would fail, with no obvious link back to "another app is running."
  // Failing immediately on startup makes the actual cause obvious right
  // away instead of five minutes into debugging a network error.
  server: { port: 5175, strictPort: true },
});
