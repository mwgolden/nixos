import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development, Vite serves the front end and passes /api to the server
// (python -m ui.server). The server only accepts its own Host and Origin,
// so the proxy sends those. See ui/README.md for signing in.
const server = `http://127.0.0.1:${process.env.NIXLAB_UI_PORT ?? 8470}`;

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    proxy: {
      "/api": {
        target: server,
        changeOrigin: true,
        headers: { origin: server },
      },
    },
  },
});
