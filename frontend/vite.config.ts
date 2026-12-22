import { defineConfig } from "vite";

// Dev: `npm run dev` proxies the sockets and API to the FastAPI server on :8000.
export default defineConfig({
  build: { rollupOptions: { input: ["index.html", "dictate.html", "room.html"] } },
  server: {
    proxy: {
      "/ws": { target: "ws://127.0.0.1:8000", ws: true },
      "/api": { target: "http://127.0.0.1:8000", ws: true },
      "/usage": "http://127.0.0.1:8000",
    },
  },
});
