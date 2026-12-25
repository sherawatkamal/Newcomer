import type { Maturity } from "./features";

export interface Change {
  title: string;
  /** Of the commit. */
  date: string;
  maturity: Maturity;
  points: string[];
}

/** Newest first, from the project's Git history. */
export const changelog: Change[] = [
  {
    title: "Preparation of 0.1.0-alpha",
    date: "2026-12-25",
    maturity: "implemented",
    points: [
      "Not released yet. The first version is a Developer Preview under the Apache 2.0 license.",
      "newcomer doctor checks that a computer has what Newcomer needs.",
      "Models that Ollama reports as running in its cloud are refused.",
    ],
  },
  {
    title: "Local dashboard",
    date: "2026-12-25",
    maturity: "implemented",
    points: ["newcomer serve opens a web application on your own computer to start, watch and read investigations."],
  },
  {
    title: "Stricter rule for “verified”",
    date: "2026-12-25",
    maturity: "implemented",
    points: [
      "A repair is verified only if every test that passed before is named and still passes. Totals and exit codes are no longer enough.",
      "Reads Mocha's tests by name.",
      "Fixed two bugs that had ended runs of the second evaluation. Its results stay as they were.",
    ],
  },
  {
    title: "Evaluated on public projects",
    date: "2026-12-25",
    maturity: "experimental",
    points: [
      "First five projects: three right patches, one wrong one, one without a patch.",
      "Three more: none repaired.",
      "No repair was verified in any of the eight runs.",
    ],
  },
  {
    title: "Automatic repair",
    date: "2026-12-25",
    maturity: "experimental",
    points: [
      "Turns an intervention-validated diagnosis into a patch, and verifies it like any other.",
      "On the six sample repositories, it made six patches that the tool accepted. Four were right.",
    ],
  },
  {
    title: "Diagnostic agent",
    date: "2026-12-24",
    maturity: "experimental",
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
      "Compares every test with an unpatched run: by name for pytest and node --test, by totals for unittest, otherwise by exit code. Since then, only names count for “verified”.",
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
