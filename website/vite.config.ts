import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import { seo } from "./seo.ts";
import { pages } from "./src/config/pages.ts";
import { BASE_PATH } from "./src/config/urls.ts";

const html = (path: string) => fileURLToPath(new URL(`${path}index.html`, import.meta.url));

export default defineConfig({
  base: BASE_PATH,
  appType: "mpa",
  plugins: [react(), tailwindcss(), seo()],
  build: {
    rolldownOptions: {
      input: Object.fromEntries(Object.entries(pages).map(([id, page]) => [id, html(page.path)])),
    },
  },
});
