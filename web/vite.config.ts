import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server forwards /api to the Research API, playing the API gateway's role locally.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://localhost:8000" } },
});
