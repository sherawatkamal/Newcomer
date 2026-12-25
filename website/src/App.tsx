import { domAnimation, LazyMotion, MotionConfig } from "motion/react";
import { Architecture } from "./sections/Architecture";
import { Benchmarks } from "./sections/Benchmarks";
import { Demo } from "./sections/Demo";
import { Documentation } from "./sections/Documentation";
import { Features } from "./sections/Features";
import { Footer } from "./sections/Footer";
import { Hero } from "./sections/Hero";
import { Install } from "./sections/Install";
import { Nav } from "./sections/Nav";
import { Preview } from "./sections/Preview";
import { Privacy } from "./sections/Privacy";
import { Problem } from "./sections/Problem";

export function App() {
  return (
    <LazyMotion features={domAnimation} strict>
      <MotionConfig reducedMotion="user">
        <a
          href="#main"
          className="fixed left-4 top-3 z-50 -translate-y-20 rounded-md bg-ink px-4 py-2 font-medium text-ground focus:translate-y-0"
        >
          Skip to content
        </a>
        <Nav />
        <main id="main" tabIndex={-1} className="outline-none">
          <Hero />
          <Preview />
          <Problem />
          <Features />
          <Architecture />
          <Demo />
          <Benchmarks />
          <Install />
          <Privacy />
          <Documentation />
        </main>
        <Footer />
      </MotionConfig>
    </LazyMotion>
  );
}
