/** Every number on the site. Change them here after a new evaluation.
 *  Each one needs a scope, so that it can't be shown without saying what it is about. */

export interface Metric {
  value: string;
  label: string;
  scope: string;
}

export const metrics: Metric[] = [
  // Stages 5.1 and 5.2: single runs, listed in full below.
  {
    value: "3 of 8",
    label: "public projects with a right patch",
    scope: "One run each on past failures. One more patch was accepted and is wrong. None of the repairs was verified.",
  },
  // Stage 4: the frozen evaluation on six repositories, listed in full below.
  {
    value: "4 of 6",
    label: "intervention-validated diagnoses",
    scope: "Controlled sample repositories written by the tool's author, one run each.",
  },
  // Stage 2: median of three trials each, 9.90 s one at a time and 5.36 s with two workers.
  {
    value: "1.85×",
    label: "faster with two containers",
    scope: "One lightweight workload of four experiments. Other workloads will differ.",
  },
];

/** right, wrong: the patch, by checks that the agents never saw and by reading it. none: no patch. */
export type Grade = "right" | "wrong" | "none";

export interface PublicRun {
  repo: string;
  grade: Grade;
  seconds: number;
  note: string;
}

/** Every counted run on public projects. The tool itself said at most "target resolved" about each patch. */
export const publicEvaluation = {
  date: "2026-12-25",
  source: "docs/investigate-evaluation.md",
  runs: [
    { repo: "listmonk-mcp", grade: "right", seconds: 569, note: "A class that a dependency renamed. Right only with version 2 of mcp: it breaks with 1.30.0, which the project still allows" },
    { repo: "node-extract", grade: "right", seconds: 163, note: "A dependency that was never listed" },
    { repo: "graphql-upload-minimal", grade: "wrong", seconds: 285, note: "A folder that Node.js no longer shares. The patch lists one file and misses the others" },
    { repo: "mesa", grade: "none", seconds: 291, note: "Used up its tokens, mostly on reading one file" },
    { repo: "grunt-check-outdated", grade: "right", seconds: 114, note: "A missing setting that wasn't handled" },
    { repo: "sinon", grade: "none", seconds: 708, note: "Looked mostly at another file. A bug in Newcomer then ended the run" },
    { repo: "pyparsing", grade: "none", seconds: 387, note: "Named the right cause, but ran out of tokens before a change" },
    { repo: "tablib", grade: "none", seconds: 143, note: "Named the right cause, then the model server failed" },
  ] satisfies PublicRun[],
};

/** Stage 5, on the same six samples as below: a development regression check, not independent. */
export const sampleRepairs = { accepted: 6, right: 4, verified: 1, wrong: ["form-mailer", "rate-cache"] };

export interface EvaluationRun {
  repo: string;
  /** A change that the hypothesis called for removed the original failure, as predicted. */
  validated: boolean;
  experiments: number;
  seconds: number;
  note: string;
}

export const evaluation = {
  date: "2026-12-24",
  model: "qwen3.5:9b",
  machine: "a MacBook with 18 GB of memory",
  /** The full write-up, in the repository. */
  source: "docs/investigate-evaluation.md",
  runs: [
    { repo: "guest-list", validated: true, experiments: 3, seconds: 78, note: "Two packages with incompatible versions" },
    { repo: "trail-log", validated: true, experiments: 1, seconds: 44, note: "A dependency that was never listed" },
    { repo: "form-mailer", validated: false, experiments: 6, seconds: 219, note: "Named the right cause, but its rewrite never worked" },
    { repo: "rate-cache", validated: true, experiments: 2, seconds: 92, note: "Code and config disagree on a setting's name" },
    { repo: "split-bill", validated: true, experiments: 1, seconds: 61, note: "Rounding that doesn't add up" },
    { repo: "stock-sheet", validated: false, experiments: 6, seconds: 323, note: "Named the right cause, but its fix was one change short" },
  ] satisfies EvaluationRun[],
};

/** The two medians behind the speedup, in seconds. */
export const speedup = { oneAtATime: 9.9, twoAtOnce: 5.36, trials: 3, experiments: 4 };

/** Counted in the release candidate. */
export const testSuite = { unit: 1024, docker: 126 };

/** From docs/investigate-evaluation.md. */
export const unsuccessful = [
  {
    repo: "form-mailer",
    why: "The agent tried to rewrite the code for another module and got the new code wrong four times. It never tried an older Python, although that was its second hypothesis.",
  },
  {
    repo: "stock-sheet",
    why: "Its edit removed the original error, but the new import needed one more change. It saw what it needed, yet repeated the same edit.",
  },
];

/** From docs/evaluations/stage4-diagnosis/settings.json. */
export const settings: [name: string, value: string][] = [
  ["Context", "32,768 tokens"],
  ["Rounds", "at most 6"],
  ["Experiments", "at most 12"],
  ["Model replies", "at most 30"],
  ["Time", "at most 30 minutes"],
  ["Containers at once", "2"],
];

export const limitations: string[] = [
  "Eight public projects and six samples, with one run each, say little about your project.",
  "Cases were chosen and patches graded by the AI assistant that wrote the tool. A second reader hasn't checked them yet.",
  "No repair of a public project was verified in its evaluation. “Target resolved” means that the failing command passes, and nothing more.",
  "humanize isn't counted. It failed in its evaluation and in a first rerun, and was only repaired after Newcomer was improved with it in view.",
  "Weaknesses that these runs showed were fixed afterwards. The results stay as they were.",
];
