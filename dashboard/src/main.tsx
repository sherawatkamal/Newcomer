import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./index.css";
import { takeKey } from "./lib/key";

// A new link in a tab that is already open changes only the part after #, so nothing would load again.
window.addEventListener("hashchange", () => {
  void takeKey().then((works) => { if (works) location.reload(); });
});

const root = document.getElementById("root");
if (root) void takeKey().then(() => { createRoot(root).render(<StrictMode><App /></StrictMode>); });
