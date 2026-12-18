import react from "@vitejs/plugin-react";
import path from "path";
import { defineConfig } from "vite";
import pkg from "./package.json" with { type: "json" };

export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  build: {
    rollupOptions: {
      output: {
        // React and the router change far less often than app code, so giving
        // them their own hashed chunk keeps them in the browser cache across
        // rebuilds. Deliberately not splitting recharts: route-level lazy
        // loading already isolates it into the Inventory chunk, and naming it
        // here would only turn that into a second request.
        manualChunks: {
          "react-vendor": ["react", "react-dom", "react-dom/client", "react-router", "react-router-dom"],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
      "/uploads": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
      "/card-images": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
