import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    // Always start from a clean dist so old hashed chunks never ship in a zip.
    emptyOutDir: true
  },
  server: {
	allowedHosts: [".ts.net"],
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8000"
    }
  }
});
