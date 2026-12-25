/** The investigation file that the demo replays, and what is known at each point of it.
 *  Outcomes and statuses use the same names as Newcomer's own records. */

export const PHASES = ["reproduce", "diagnose", "repair", "verify"] as const;
export type Phase = (typeof PHASES)[number];

const STATUSES = ["proposed", "supported", "weakened", "intervention_validated", "target_resolved", "repair_verified"] as const;
export type HypothesisStatus = (typeof STATUSES)[number];

const OUTCOMES = [
  "target_passes", "original_failure", "different_failure", "observed", "insufficient_evidence",
  "not_applied", "timed_out", "resource_limit", "invalid", "infrastructure_error",
] as const;
export type ExperimentOutcome = (typeof OUTCOMES)[number];

const VERDICTS = ["verified", "target_resolved", "rejected", "inconclusive", "error"] as const;
export type Verdict = (typeof VERDICTS)[number];

const EVENT_TYPES = [
  "contract", "run", "control", "hypothesis_proposed", "round_started", "experiment_finished",
  "diagnosis", "refused", "repair_proposed", "baseline", "check", "verdict",
] as const;

const KINDS = ["runtime", "variable", "package", "edit", "observe"] as const;
const TEST_RESULTS = ["passed", "failed", "skipped", "missing"] as const;
const CHECK_RESULTS = ["passed", "failed", "unclear", "unavailable"] as const;

export interface Hypothesis {
  id: string;
  category: string;
  statement: string;
}

export interface Experiment {
  id: string;
  hypothesisId: string;
  round: number;
  /** Which of the parallel containers it ran in, from 1. */
  slot: number;
  kind: (typeof KINDS)[number];
  action: string;
  prediction: string;
  queuedAt: number;
  startedAt: number;
  finishedAt: number;
  outcome: ExperimentOutcome;
  /** Did the prediction come true? null if the result can't tell. */
  met: boolean | null;
  reason: string;
  output: string;
}

export interface Check {
  name: string;
  result: (typeof CHECK_RESULTS)[number];
  detail: string;
}

export interface TestComparison {
  name: string;
  before: (typeof TEST_RESULTS)[number];
  after: (typeof TEST_RESULTS)[number];
}

export interface Verification {
  checks: Check[];
  /** All tests, or only those with another result than before if `kept` counts the rest. */
  tests: TestComparison[];
  /** Tests that passed before, and how many of them still pass. Without it, they are counted in `tests`. */
  kept?: { before: number; after: number };
  verdict: Verdict;
  reason: string;
}

export interface TraceEvent {
  /** Seconds since the start. */
  at: number;
  phase: Phase;
  actor: "model" | "code";
  type: (typeof EVENT_TYPES)[number];
  title: string;
  detail: string;
  hypothesisId?: string;
  experimentId?: string;
  check?: string;
  /** The new status of the hypothesis. */
  status?: HypothesisStatus;
}

export interface Trace {
  schema: "newcomer-site-trace/1";
  /** A sample is always labeled as one. */
  kind: "sample" | "recorded";
  notice: string;
  project: { name: string; language: string; summary: string };
  contract: { setup: string[]; command: string; expectedError: string; timeoutSeconds: number };
  hypotheses: Hypothesis[];
  experiments: Experiment[];
  /** null if the investigation ended without one. */
  repair: { explanation: string; basedOn: string; patch: string } | null;
  verification: Verification | null;
  events: TraceEvent[];
}

// --- Reading ---

type Json = Record<string, unknown>;

function fail(where: string, what: string): never {
  throw new Error(`Invalid investigation file: ${where} ${what}`);
}

function object(value: unknown, where: string): Json {
  if (typeof value !== "object" || value === null || Array.isArray(value)) fail(where, "must be an object");
  return value as Json;
}

function text(from: Json, key: string, where: string): string {
  const value = from[key];
  return typeof value === "string" ? value : fail(`${where}.${key}`, "must be text");
}

function number(from: Json, key: string, where: string): number {
  const value = from[key];
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : fail(`${where}.${key}`, "must be a number, 0 or more");
}

function oneOf<const T extends string>(from: Json, key: string, allowed: readonly T[], where: string): T {
  const value = text(from, key, where);
  return allowed.find((item) => item === value) ?? fail(`${where}.${key}`, `can't be "${value}"`);
}

function list<T>(from: Json, key: string, where: string, read: (item: Json, where: string) => T): T[] {
  const value = from[key];
  if (!Array.isArray(value)) fail(`${where}.${key}`, "must be a list");
  return value.map((item, index) => read(object(item, `${key}[${index}]`), `${key}[${index}]`));
}

/** Checks a file completely, so that the components never have to guess. */
export function parseTrace(input: unknown): Trace {
  const root = object(input, "the file");
  const project = object(root.project, "project");
  const contract = object(root.contract, "contract");
  const setup = contract.setup;
  if (!Array.isArray(setup) || !setup.every((item) => typeof item === "string")) {
    fail("contract.setup", "must be a list of commands");
  }

  const hypotheses = list(root, "hypotheses", "file", (item, where) => ({
    id: text(item, "id", where),
    category: text(item, "category", where),
    statement: text(item, "statement", where),
  }));
  const knownHypothesis = (id: string, where: string) =>
    hypotheses.some((hypothesis) => hypothesis.id === id) ? id : fail(where, `names an unknown hypothesis, ${id}`);

  const experiments = list(root, "experiments", "file", (item, where): Experiment => {
    const met = item.met;
    if (typeof met !== "boolean" && met !== null) fail(`${where}.met`, "must be true, false or null");
    const experiment = {
      id: text(item, "id", where),
      hypothesisId: knownHypothesis(text(item, "hypothesisId", where), where),
      round: number(item, "round", where),
      slot: number(item, "slot", where),
      kind: oneOf(item, "kind", KINDS, where),
      action: text(item, "action", where),
      prediction: text(item, "prediction", where),
      queuedAt: number(item, "queuedAt", where),
      startedAt: number(item, "startedAt", where),
      finishedAt: number(item, "finishedAt", where),
      outcome: oneOf(item, "outcome", OUTCOMES, where),
      met,
      reason: text(item, "reason", where),
      output: text(item, "output", where),
    };
    if (experiment.queuedAt > experiment.startedAt || experiment.startedAt > experiment.finishedAt) {
      fail(where, "has times out of order");
    }
    return experiment;
  });

  let verification: Trace["verification"] = null;
  if (root.verification != null) {
    const from = object(root.verification, "verification");
    verification = {
      checks: list(from, "checks", "verification", (item, where) => ({
        name: text(item, "name", where),
        result: oneOf(item, "result", CHECK_RESULTS, where),
        detail: text(item, "detail", where),
      })),
      tests: list(from, "tests", "verification", (item, where) => ({
        name: text(item, "name", where),
        before: oneOf(item, "before", TEST_RESULTS, where),
        after: oneOf(item, "after", TEST_RESULTS, where),
      })),
      verdict: oneOf(from, "verdict", VERDICTS, "verification"),
      reason: text(from, "reason", "verification"),
    };
    if (from.kept !== undefined) {
      const kept = object(from.kept, "verification.kept");
      verification.kept = { before: number(kept, "before", "verification.kept"), after: number(kept, "after", "verification.kept") };
    }
  }

  let repair: Trace["repair"] = null;
  if (root.repair != null) {
    const from = object(root.repair, "repair");
    repair = {
      explanation: text(from, "explanation", "repair"),
      basedOn: text(from, "basedOn", "repair"),
      patch: text(from, "patch", "repair"),
    };
  }

  let previous = 0;
  const events = list(root, "events", "file", (item, where): TraceEvent => {
    const event: TraceEvent = {
      at: number(item, "at", where),
      phase: oneOf(item, "phase", PHASES, where),
      actor: oneOf(item, "actor", ["model", "code"], where),
      type: oneOf(item, "type", EVENT_TYPES, where),
      title: text(item, "title", where),
      detail: text(item, "detail", where),
    };
    if (event.at < previous) fail(where, "is earlier than the event before it");
    previous = event.at;
    if (item.hypothesisId !== undefined) {
      event.hypothesisId = knownHypothesis(text(item, "hypothesisId", where), where);
    }
    if (item.experimentId !== undefined) {
      const id = text(item, "experimentId", where);
      if (!experiments.some((experiment) => experiment.id === id)) fail(where, `names an unknown experiment, ${id}`);
      event.experimentId = id;
    }
    if (item.check !== undefined) {
      const name = text(item, "check", where);
      if (!verification?.checks.some((check) => check.name === name)) fail(where, `names an unknown check, ${name}`);
      event.check = name;
    }
    if (item.status !== undefined) event.status = oneOf(item, "status", STATUSES, where);
    return event;
  });
  if (events.length === 0) fail("events", "must not be empty");

  return {
    schema: oneOf(root, "schema", ["newcomer-site-trace/1"], "file"),
    kind: oneOf(root, "kind", ["sample", "recorded"], "file"),
    notice: text(root, "notice", "file"),
    project: {
      name: text(project, "name", "project"),
      language: text(project, "language", "project"),
      summary: text(project, "summary", "project"),
    },
    contract: {
      setup,
      command: text(contract, "command", "contract"),
      expectedError: text(contract, "expectedError", "contract"),
      timeoutSeconds: number(contract, "timeoutSeconds", "contract"),
    },
    hypotheses,
    experiments,
    repair,
    verification,
    events,
  };
}

// --- Replaying ---

export type ExperimentProgress = "hidden" | "queued" | "running" | "finished";

export interface Moment {
  event: TraceEvent;
  /** Only hypotheses proposed so far. */
  hypotheses: { hypothesis: Hypothesis; status: HypothesisStatus }[];
  experiments: { experiment: Experiment; progress: ExperimentProgress }[];
  patchReady: boolean;
  checks: Check[];
  finished: boolean;
}

/** Everything known once the event at `index` has happened. */
export function momentAt(trace: Trace, index: number): Moment {
  const last = trace.events.length - 1;
  const position = Math.min(Math.max(index, 0), last);
  const seen = trace.events.slice(0, position + 1);
  const event = seen.at(-1) as TraceEvent;

  const statuses = new Map<string, HypothesisStatus>();
  const done = new Set<string>();
  const checked = new Set<string>();
  for (const { type, hypothesisId, experimentId, status, check } of seen) {
    if (type === "hypothesis_proposed" && hypothesisId) statuses.set(hypothesisId, "proposed");
    if (hypothesisId && status) statuses.set(hypothesisId, status);
    if (type === "experiment_finished" && experimentId) done.add(experimentId);
    if (check) checked.add(check);
  }
  const rounds = seen.filter((item) => item.type === "round_started").length;

  return {
    event,
    hypotheses: trace.hypotheses.flatMap((hypothesis) => {
      const status = statuses.get(hypothesis.id);
      return status ? [{ hypothesis, status }] : [];
    }),
    experiments: trace.experiments.map((experiment) => {
      let progress: ExperimentProgress = "hidden";
      if (done.has(experiment.id)) progress = "finished";
      else if (experiment.round <= rounds) progress = experiment.startedAt <= event.at ? "running" : "queued";
      return { experiment, progress };
    }),
    patchReady: seen.some((item) => item.type === "repair_proposed"),
    checks: trace.verification?.checks.filter((check) => checked.has(check.name)) ?? [],
    finished: position === last,
  };
}

/** The events a short demonstration stops at: the last of each group of similar events. */
export function keyMoments(trace: Trace): number[] {
  return trace.events.flatMap((event, index) => (trace.events[index + 1]?.type === event.type ? [] : [index]));
}

export interface DiffLine {
  kind: "file" | "hunk" | "added" | "removed" | "context";
  text: string;
  before?: number;
  after?: number;
}

/** Splits a unified diff into lines with their numbers. */
export function parseDiff(patch: string): DiffLine[] {
  let before = 0;
  let after = 0;
  let inHunk = false;
  return patch.replace(/\n$/, "").split("\n").map((line): DiffLine => {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
    if (hunk) {
      before = Number(hunk[1]);
      after = Number(hunk[2]);
      inHunk = true;
      return { kind: "hunk", text: line };
    }
    if (line.startsWith("diff ")) inHunk = false;
    if (!inHunk || line.startsWith("\\")) return { kind: "file", text: line };
    if (line.startsWith("+")) return { kind: "added", text: line.slice(1), after: after++ };
    if (line.startsWith("-")) return { kind: "removed", text: line.slice(1), before: before++ };
    return { kind: "context", text: line.slice(1), before: before++, after: after++ };
  });
}
