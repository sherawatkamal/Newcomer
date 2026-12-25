import type { LucideIcon } from "lucide-react";
import { Boxes, FileClock, GitBranch, LayoutDashboard, Repeat2, ShieldCheck, SquarePen, Stethoscope, TestTubeDiagonal } from "lucide-react";

/** implemented: works and is tested. experimental: works, but often doesn't succeed. planned: not available yet. */
export type Maturity = "implemented" | "experimental" | "planned";

export interface Feature {
  title: string;
  icon: LucideIcon;
  maturity: Maturity;
  body: string;
  /** Who does this: the model proposes, code executes and decides. */
  actor: "model" | "code";
  flag?: string;
}

export const features: Feature[] = [
  {
    title: "Failure reproduction",
    icon: Repeat2,
    maturity: "implemented",
    actor: "code",
    body: "Runs your setup and the failing command twice, each time in a new container, and compares the two failures. If they don't match, it says so and stops there.",
    flag: "--command",
  },
  {
    title: "Competing hypotheses",
    icon: GitBranch,
    maturity: "experimental",
    actor: "model",
    body: "A local model reads the failure and the files it needs, then proposes explanations. It must have at least two before it may test any of them.",
    flag: "--diagnose",
  },
  {
    title: "Parallel Docker experiments",
    icon: Boxes,
    maturity: "implemented",
    actor: "code",
    body: "Each experiment changes something in its own container, then reruns your command. Two run at once if there is enough memory.",
    flag: "--experiments",
  },
  {
    title: "Deterministic guardrails",
    icon: ShieldCheck,
    maturity: "implemented",
    actor: "code",
    body: "An experiment or patch that touches tests, their settings or CI files doesn't count. The model has no way to change the failing command or set a result.",
  },
  {
    title: "Targeted repair",
    icon: SquarePen,
    maturity: "experimental",
    actor: "model",
    body: "Turns an intervention-validated diagnosis into a small patch. It fails more often than it works, so read every patch. You can also verify a repair you wrote yourself.",
    flag: "--fix",
  },
  {
    title: "Independent verification",
    icon: TestTubeDiagonal,
    maturity: "implemented",
    actor: "code",
    body: "Applies the patch to a fresh copy in a clean container, installs everything again, and compares each test with a run without the patch. Only pytest, node --test and Mocha name every test, so with others the result is at most “target resolved”.",
    flag: "--repairs",
  },
  {
    title: "Persistent traces",
    icon: FileClock,
    maturity: "implemented",
    actor: "code",
    body: "Every event, command output and decision is saved in a SQLite file on your computer. Reopen any investigation later, or export all of it as JSON.",
    flag: "--show ID --json",
  },
  {
    title: "Local dashboard",
    icon: LayoutDashboard,
    maturity: "implemented",
    actor: "code",
    body: "A web application on your own computer to start, watch and read investigations. It uses the same engine and the same saved records as the command line.",
    flag: "newcomer serve",
  },
  {
    title: "Setup check",
    icon: Stethoscope,
    maturity: "implemented",
    actor: "code",
    body: "Checks Git, Docker, memory, disk space and the model, and says what to do about what is missing. It installs and changes nothing.",
    flag: "newcomer doctor",
  },
];
