/** Turns the saved investigations in ../docs/demos into files for the replay:
 *
 *    node record.ts
 *
 *  Everything comes from the records. Only the names, summaries and notices below are written by hand. */
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Experiment, HypothesisStatus, Phase, TestComparison, Trace, TraceEvent } from "./src/lib/trace.ts";

/** The parts of a record that are used here. The format is described in docs/investigate-interfaces.md. */
interface Change {
  kind: string;
  path?: string;
  old?: string;
  new?: string;
  name?: string;
  version?: string | null;
}
interface Suite {
  before: { tests: { name: string; outcome: string }[] };
  after: { tests: { name: string; outcome: string }[] };
}
interface SavedRun {
  demonstration: { project: string; commit: string };
  outputs: Record<string, string>;
  patches: Record<string, string>;
  events: { at: string; type: string; data: Record<string, unknown> }[];
  investigation: {
    contract: { setup: string[]; command: string; expected_error: string; timeout_seconds: number };
    control: { failures: { error_type: string; message: string }[] };
    hypotheses: { hypothesis: { id: string; category: string; statement: string } }[];
    experiments: {
      experiment: {
        id: string;
        proposal: {
          hypothesis_id: string;
          action: { kind: string; command?: string; changes: Change[] };
          expectation: { kind: string; contains?: string };
        };
      };
      executions: { id: string; role: string }[];
      result: { outcome: Experiment["outcome"]; prediction: string; reason: string };
    }[];
    repairs: {
      candidate: { id: string; based_on: string; proposal: { explanation: string } };
      result: {
        verdict: NonNullable<Trace["verification"]>["verdict"];
        reason: string;
        checks: NonNullable<Trace["verification"]>["checks"];
        suites: Suite[];
      };
    }[];
  };
}

export const RECORDED = {
  humanize: {
    language: "Python",
    summary: "Formats numbers and time spans for people",
    notice:
      "A development rerun, not an independent success. This case failed in its evaluation and in a first rerun. " +
      "Newcomer was then improved with it in view, and this second rerun succeeded.",
  },
  "listmonk-mcp": {
    language: "Python",
    summary: "Connects AI tools to the newsletter manager listmonk",
    notice:
      "An evaluation run. The failing command passes, but the repair isn't verified. The patch works with mcp 2.4.1 and " +
      "breaks with mcp 1.30.0, which the project still allows.",
  },
  "graphql-upload-minimal": {
    language: "Node.js",
    summary: "Handles file uploads in GraphQL servers",
    notice:
      "An evaluation run with a wrong patch. It makes one file loadable again, but the other files of the same folder " +
      "still can't be loaded. Newcomer said that its patch needs a review.",
  },
} as const;

export type RecordedName = keyof typeof RECORDED;

const OUTPUT_LINES = 14;
const CHECKS: Record<string, string> = {
  policy_checked: "policy",
  patch_applied: "patch",
  target_checked: "target",
  regression_checked: "regression",
  acceptance_checked: "acceptance",
};

export const recordPath = (name: RecordedName) => new URL(`../docs/demos/${name}/trace.json`, import.meta.url);

/** The last lines of an output, which name the error. */
function ending(output: string): string {
  const lines = output.trimEnd().split("\n").map((line) => line.trimEnd());
  if (output.trim() === "") return "(no output)";
  return (lines.length > OUTPUT_LINES ? ["…", ...lines.slice(-OUTPUT_LINES)] : lines)
    .map((line) => (line.length > 400 ? `${line.slice(0, 400)}…` : line))
    .join("\n");
}

/** For an edit, the first line that it adds. */
function describe(change: Change): string {
  if (change.kind === "edit") {
    const old = new Set((change.old ?? "").split("\n"));
    const added = (change.new ?? "").split("\n").find((line) => !old.has(line) && line.trim() !== "");
    return `Edit ${change.path}${added ? `: ${added.trim()}` : ""}`;
  }
  return `Set ${change.kind} ${change.name ?? ""} ${change.version ?? ""}`.trim();
}

/** Which tests changed, and how many of those that passed before still do. */
function compare(suites: Suite[]): Pick<NonNullable<Trace["verification"]>, "tests" | "kept"> {
  const result = (outcome: string | undefined): TestComparison["before"] =>
    outcome === "passed" || outcome === "failed" || outcome === "skipped" ? outcome : "missing";
  const tests: NonNullable<Trace["verification"]>["tests"] = [];
  const kept = { before: 0, after: 0 };
  for (const suite of suites) {
    const before = new Map(suite.before.tests.map((test) => [test.name, test.outcome]));
    const after = new Map(suite.after.tests.map((test) => [test.name, test.outcome]));
    for (const [name, outcome] of before) {
      if (outcome === "passed") {
        kept.before += 1;
        if (after.get(name) === "passed") kept.after += 1;
      }
    }
    for (const [name, outcome] of after) {
      const pair = { name, before: result(before.get(name)), after: result(outcome) };
      if (pair.before !== pair.after) tests.push(pair);
    }
    for (const [name, outcome] of before) {
      if (outcome === "passed" && !after.has(name)) tests.push({ name, before: "passed", after: "missing" });
    }
  }
  return { tests, kept };
}

export function convert(record: SavedRun, name: RecordedName): Trace {
  const { investigation, events: saved, outputs, patches } = record;
  const { contract } = investigation;
  const start = Date.parse(saved[0]?.at ?? "");
  const seconds = (at: string) => Math.floor((Date.parse(at) - start) / 1000);
  const repair = investigation.repairs.at(-1);

  const experiments: Experiment[] = [];
  const events: TraceEvent[] = [];
  let round = 0;
  let runs = 0;
  let previous = "";

  const add = (at: number, phase: Phase, actor: "model" | "code", type: TraceEvent["type"], title: string, detail: string, more: Partial<TraceEvent> = {}) =>
    events.push({ at, phase, actor, type, title, detail, ...more });
  const times = (type: string, id: string) =>
    seconds(saved.find((event) => event.type === type && idOf(event.data) === id)?.at ?? "");

  for (const { at: time, type, data } of saved) {
    const at = seconds(time);
    if (type === "contract_frozen") {
      add(at, "reproduce", "code", "contract", "Contract frozen", "Setup, failing command and expected error can't change from here on.");
    } else if (type === "run_finished") {
      runs += 1;
      add(at, "reproduce", "code", "run", `Run ${data.run} ${data.status}`, runs === 1 ? "In a new container." : "In another new container.");
    } else if (type === "runs_compared") {
      const { reason } = data.comparison as { reason: string };
      add(at, "reproduce", "code", "run", "Both runs compared", reason);
    } else if (type === "control_finished") {
      const failure = investigation.control.failures[0];
      add(at, "reproduce", "code", "control", "Control run failed too", `The prepared image shows the failure without any change: ${failure?.error_type || failure?.message || "same command"}.`);
    } else if (type === "hypothesis_proposed") {
      const { id, statement } = data.hypothesis as { id: string; statement: string };
      add(at, "diagnose", "model", "hypothesis_proposed", `${id} proposed`, statement, { hypothesisId: id });
    } else if (type === "tool_call_refused") {
      add(at, "diagnose", "code", "refused", `Request refused: ${data.tool}`, String(data.reason));
    } else if (type === "experiment_scheduled") {
      const id = idOf(data);
      const item = investigation.experiments.find(({ experiment }) => experiment.id === id);
      if (!item) throw new Error(`${name}: ${id} has no result`);
      const { action, expectation, hypothesis_id: hypothesisId } = item.experiment.proposal;
      const described =
        action.kind === "observe" ? `Run ${action.command}` : [...new Set(action.changes.map(describe))].join("; ");
      if (previous !== "experiment_scheduled") {
        round += 1;
        add(at, "diagnose", "model", "round_started", `${id} proposed`, `${described}, to test ${hypothesisId}.`);
      }
      const execution = item.executions.find(({ role }) => role === (action.kind === "observe" ? "observation" : "target")) ?? item.executions.at(-1);
      experiments.push({
        id,
        hypothesisId,
        round,
        slot: 1,
        kind: action.kind === "observe" ? "observe" : (action.changes[0]?.kind as Experiment["kind"]),
        action: described,
        prediction: expectation.kind === "output" ? `The output contains ${expectation.contains}` : `${contract.command} passes`,
        queuedAt: at,
        startedAt: times("experiment_started", id),
        finishedAt: times("experiment_completed", id),
        outcome: item.result.outcome,
        met: item.result.prediction === "met" ? true : item.result.prediction === "contradicted" ? false : null,
        reason: item.result.reason,
        output: ending(outputs[execution?.id ?? ""] ?? ""),
      });
    } else if (type === "experiment_completed") {
      const id = idOf(data);
      const item = experiments.find((experiment) => experiment.id === id) as Experiment;
      const title = item.met === null ? "undecided" : item.met ? "came out as predicted" : "against the prediction";
      add(at, "diagnose", "code", "experiment_finished", `${id}: ${title}`, item.reason, { experimentId: id, hypothesisId: item.hypothesisId });
    } else if (type === "hypothesis_status_updated") {
      const status = data.status as HypothesisStatus;
      const cause = events.findLast((event) => event.experimentId === data.because_of);
      if (cause) {
        cause.status = status;
        cause.detail = String(data.reason);
      } else {
        const verdict = events.findLast((event) => event.type === "verdict");
        if (verdict) Object.assign(verdict, { status, hypothesisId: data.hypothesis });
      }
    } else if (type === "diagnosis_recorded") {
      const { reason } = data.diagnosis as { reason: string };
      add(at, "diagnose", "code", "diagnosis", "Diagnosis accepted", reason);
    } else if (type === "patch_created") {
      add(at, "repair", "code", "repair_proposed", "Patch created", `From the change in ${repair?.candidate.based_on}. Nothing is applied to the user's files.`);
    } else if (type === "baseline_recorded") {
      add(at, "verify", "code", "baseline", "Run without the patch recorded", "In a new container, to compare with.");
    } else if (type === "clean_environment_prepared") {
      for (const check of ["setup", "environment"]) addCheck(at, check);
    } else if (type in CHECKS) {
      addCheck(at, CHECKS[type] as string);
    } else if (type === "verification_finished") {
      const verified = repair?.result.verdict === "verified";
      add(at, "verify", "code", "verdict", verified ? "Verified" : "Target resolved, needs review", repair?.result.reason ?? "");
    }
    if (type !== "command_started" && type !== "command_finished") previous = type;
  }

  function addCheck(at: number, check: string) {
    const found = repair?.result.checks.find((item) => item.name === check);
    if (found) add(at, "verify", "code", "check", `${check[0]?.toUpperCase()}${check.slice(1)}: ${found.result}`, found.detail, { check });
  }

  const { language, summary, notice } = RECORDED[name];
  return {
    schema: "newcomer-site-trace/1",
    kind: "recorded",
    notice,
    project: { name, language, summary },
    contract: {
      setup: contract.setup,
      command: contract.command,
      expectedError: contract.expected_error,
      timeoutSeconds: contract.timeout_seconds,
    },
    hypotheses: investigation.hypotheses.map(({ hypothesis: { id, category, statement } }) => ({ id, category, statement })),
    experiments,
    repair: repair
      ? { explanation: repair.candidate.proposal.explanation, basedOn: repair.candidate.based_on, patch: `${(patches[repair.candidate.id] ?? "").trimEnd()}\n` }
      : null,
    verification: repair
      ? {
          checks: repair.result.checks.map(({ name: check, result, detail }) => ({ name: check, result, detail })),
          ...compare(repair.result.suites),
          verdict: repair.result.verdict,
          reason: repair.result.reason,
        }
      : null,
    events,
  };
}

/** Events name an experiment by its id, or contain all of it. */
function idOf(data: Record<string, unknown>): string {
  const { experiment } = data;
  return typeof experiment === "string" ? experiment : ((experiment as { id?: string } | undefined)?.id ?? "");
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  for (const name of Object.keys(RECORDED) as RecordedName[]) {
    const trace = convert(JSON.parse(readFileSync(recordPath(name), "utf8")) as SavedRun, name);
    writeFileSync(new URL(`src/data/${name}.json`, import.meta.url), `${JSON.stringify(trace, null, 2)}\n`);
    console.log(`${name}: ${trace.events.length} events`);
  }
}
