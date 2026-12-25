import type { Maturity } from "./features";

export interface Change {
  title: string;
  /** Of the commit. Missing while it is being worked on. */
  date?: string;
  maturity: Maturity;
  points: string[];
}

/** Newest first, from the project's Git history. */
export const changelog: Change[] = [
  {
    title: "Automatic repair",
    maturity: "development",
    points: ["Turns an intervention-validated diagnosis into a patch, and verifies it like any other. Not evaluated yet."],
  },
  {
    title: "Diagnostic agent",
    date: "2026-12-24",
    maturity: "beta",
    points: [
      "A local model reads files, proposes hypotheses and tests them with changes in separate containers.",
      "Evaluated on six sample repositories, with 4 intervention-validated diagnoses.",
      "Corrected afterwards: a failed prediction weakens a hypothesis instead of refuting it, and a used-up budget is reported as such.",
    ],
  },
  {
    title: "Repair verification",
    date: "2026-12-24",
    maturity: "implemented",
    points: [
      "Checks a patch in a clean container, without a model.",
      "Compares every test with an unpatched run: by name for pytest and node --test, by totals for unittest, otherwise by exit code.",
    ],
  },
  {
    title: "Parallel experiments",
    date: "2026-12-24",
    maturity: "implemented",
    points: [
      "Runs competing explanations in separate containers, two at a time if memory allows.",
      "Experiments that change tests, their settings or CI files are invalid.",
    ],
  },
  {
    title: "Failure reproduction",
    date: "2026-12-24",
    maturity: "implemented",
    points: [
      "Fixes the commands and the expected error before anything runs, then reproduces the failure twice.",
      "Reads failures from pytest, unittest, node --test, Python, Node and npm.",
    ],
  },
  {
    title: "README testing and the sandbox",
    date: "2026-12-23",
    maturity: "implemented",
    points: ["Newcomer's first mode: an agent follows a project's README in a container and reports where it gets stuck."],
  },
];
