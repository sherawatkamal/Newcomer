import { domAnimation, LazyMotion, MotionConfig } from "motion/react";
import type { ReactNode } from "react";
import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { CurrentPage } from "./components/page";
import type { PageId } from "./config/pages";
import { Footer } from "./sections/Footer";
import { Nav } from "./sections/Nav";
import "./index.css";

/** The browser looks for the #section of an address before React has made it. */
function ScrollToHash() {
  useEffect(() => {
    const id = window.location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView({ behavior: "instant" });
  }, []);
  return null;
}

/** Puts a page into the frame that all pages share. */
export function mount(page: PageId, content: ReactNode) {
  const root = document.getElementById("root");
  if (!root) throw new Error("The page has no #root");
  createRoot(root).render(
    <StrictMode>
      <LazyMotion features={domAnimation} strict>
        <MotionConfig reducedMotion="user">
          <CurrentPage value={page}>
            <a
              href="#main"
              className="fixed left-4 top-3 z-50 -translate-y-20 rounded-md bg-ink px-4 py-2 font-medium text-ground focus:translate-y-0"
            >
              Skip to content
            </a>
            <Nav />
            <main id="main" tabIndex={-1} className="outline-none">{content}</main>
            <Footer />
            <ScrollToHash />
          </CurrentPage>
        </MotionConfig>
      </LazyMotion>
    </StrictMode>,
  );
}
