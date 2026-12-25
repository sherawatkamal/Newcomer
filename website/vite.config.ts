import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  // Relative asset URLs: the same build works at a domain root and under any GitHub Pages
  // repository subpath. The site is one page, so there are no nested routes to break this.
  base: "./",
  plugins: [react(), tailwindcss()],
});
