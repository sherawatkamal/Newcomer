/** Every number on the site. Change them here after a new evaluation.
 *  Each one needs a scope, so that it can't be shown without saying what it is about. */

export interface Metric {
  value: string;
  label: string;
  scope: string;
}

/** Historical development measurements, to be replaced after the final evaluation. */
export const metrics: Metric[] = [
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
  // Stage 4: 777 unit tests and 111 Docker tests.
  {
    value: "888",
    label: "automated tests passing",
    scope: "Newcomer's own test suite at the end of stage 4. It says nothing about diagnosis quality.",
  },
];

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

export const testSuite = { unit: 777, docker: 111 };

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
  "Six small repositories written by the tool's author say little about real projects.",
  "Correctness was graded by the AI assistant that wrote the agent. A second reader hasn't checked it yet.",
  "The weaknesses these runs showed were fixed afterwards. The results stay as they were.",
  "No repair success rate exists yet, because automatic repair hasn't been evaluated.",
];
