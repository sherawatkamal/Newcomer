import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/** Where `newcomer serve` runs during development. */
const server = process.env.NEWCOMER_SERVER ?? "http://127.0.0.1:8765";
const page = "http://127.0.0.1:5173";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // Inside the Python package, so that it is installed with it.
    outDir: "../src/newcomer/web/static",
    emptyOutDir: true,
    // The server allows no fonts or scripts inside other files.
    assetsInlineLimit: 0,
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "^/(api/|open)": {
        target: server,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on("proxyReq", (request) => {
            // The server answers only its own page. Any other origin stays as it is, and is refused.
            if (request.getHeader("origin") === page) request.setHeader("origin", server);
          });
        },
      },
    },
  },
});
