import { defineConfig } from "vite";

// Dev: `npm run dev` proxies the socket and API to the FastAPI server on :8000.
export default defineConfig({
  server: {
    proxy: {
      "/ws": { target: "ws://127.0.0.1:8000", ws: true },
      "/usage": "http://127.0.0.1:8000",
    },
  },
});
