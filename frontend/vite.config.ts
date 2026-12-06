import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const API_TARGET = process.env.API_TARGET ?? "http://api:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    // Windows bind mounts don't forward file events into Docker.
    watch: { usePolling: true, interval: 300 },
    proxy: {
      "/api": {
        target: API_TARGET,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api/, ""),
      },
      // The API tester page talks to the API's Socket.IO (live progress events).
      "/socket.io": { target: API_TARGET, changeOrigin: true, ws: true },
    },
  },
});
