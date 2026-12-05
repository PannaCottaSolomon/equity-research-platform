import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server forwards /api to the Research API, playing the load balancer's role locally.
// API_TARGET is set by Docker Compose; running directly, the API is on localhost:8000.
const target = process.env.API_TARGET ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": { target, changeOrigin: true } } },
  preview: { proxy: { "/api": { target, changeOrigin: true } } },
});
