/** What the server sends: src/newcomer/web/views.py and src/newcomer/investigate/schemas.py. */

export type Status =
  | "running" | "unfinished" | "verified" | "target_resolved" | "rejected" | "cause_found" | "likely_cause"
  | "reproduced" | "not_reproduced" | "setup_failed" | "inconclusive" | "blocked" | "budget_exhausted"
  | "cancelled" | "error" | "unreadable";
export type Mode = "reproduce" | "diagnose" | "repair";
export type StageState = "done" | "active" | "waiting" | "not_reached" | "not_requested";
export type StageName = "reproduce" | "diagnose" | "repair" | "verify";

export interface Result { status: Status; headline: string; reason: string; note: string }

export interface Summary {
  id: string; created_at: string; last_event_at: string; repo: string; command: string; mode: Mode;
  result: Result; experiments: number; repairs: number; model: string; tokens: number; model_seconds: number;
}

export interface Job {
  id: string; state: "starting" | "running" | "cancelling" | "finished" | "failed" | "cancelled"; active: boolean;
  mode: Mode; repo: string; command: string; model: string | null; started_at: string;
  investigation_id: string | null; message: string; lines: string[];
}

export interface EventLine { seq: number; at: string; type: string; text: string }

export interface Sandbox {
  container: string; label: string;
  kind: "run" | "preparation" | "control" | "experiment" | "baseline" | "verification";
  started_at: string; ended_at: string | null;
}

export interface Execution {
  id: string; role: string; command: string; exit_code: number | null; timed_out: boolean; truncated: boolean;
  lines: number; seconds: number;
}
export interface EvidenceRef { execution_id: string; first_line: number; last_line: number; text: string }
export interface Failure {
  test: string; error_type: string; message: string; raw_message: string;
  location: { path: string; line: number; function: string } | null; evidence: EvidenceRef;
}
export interface Fingerprint { execution_id: string; kind: string; exit_code: number | null; failures: Failure[] }
export interface Comparison { result: "same" | "different" | "uncertain"; reason: string }
export interface Environment { system: string; runtimes: Record<string, string> }

export interface Run {
  number: number; container: string; status: string; detail: string; executions: Execution[];
  environment: Environment | null; fingerprint: Fingerprint | null;
}

export type Change =
  | { kind: "edit"; path: string; old: string; new: string }
  | { kind: "variable"; name: string; value: string }
  | { kind: "package"; language: string; name: string; version: string }
  | { kind: "runtime"; language: string; version: string };
export type Action =
  | { kind: "observe"; command: string; changes: Change[] }
  | { kind: "intervene"; changes: Change[] };
export type Expectation =
  | { kind: "target"; result: "passes" | "original_failure" | "different_failure"; error: string }
  | { kind: "output"; contains: string; lacks: string; exit_code: number | null };

export interface Violation { when: string; path: string; reason: string }
export interface ExperimentState {
  experiment: {
    id: string;
    proposal: { hypothesis_id: string; action: Action; expectation: Expectation; builds_on: string | null };
  };
  container: string;
  executions: Execution[];
  result: {
    outcome: string; prediction: "met" | "contradicted" | "undecided"; reason: string;
    evidence: { source: string; summary: string; ref: EvidenceRef | null }[];
    violations: Violation[]; changed_files: string[]; duplicate_of: string; limits: string[];
    timing: { queue_seconds: number; run_seconds: number };
  } | null;
}
export interface HypothesisState {
  hypothesis: { id: string; statement: string; category: string };
  status: string; reason: string; abandoned: string;
}

export interface SuiteRun {
  command: string; execution_id: string; exit_code: number | null; level: "tests" | "counts" | "exit_code";
  counts: { passed: number; failed: number; skipped: number; could_not_run: number };
  tests: { name: string; outcome: string }[]; problem: string; names_missing: string;
}
export interface SuiteComparison {
  command: string; before: SuiteRun; after: SuiteRun; result: "kept" | "regressed" | "unclear" | "nothing_to_keep" | "unproven";
  reason: string; regressions: string[]; now_passing: string[]; still_failing: string[]; limits: string[];
}
export interface Check {
  name: string; result: "passed" | "failed" | "unclear" | "unavailable"; detail: string; execution_id: string;
}
export type Verdict = "verified" | "target_resolved" | "verified_without_regression_tests" | "rejected" | "inconclusive" | "error";
export interface RepairState {
  candidate: {
    id: string; source: "given" | "experiment" | "model"; based_on: string;
    proposal: { explanation: string; hypothesis_id: string | null; edits: { path: string }[] };
  };
  patch: { sha256: string; file: string; files: string[]; lines: number; seems_secret: boolean } | null;
  container: string;
  executions: Execution[];
  result: {
    verdict: Verdict; reason: string; checks: Check[]; suites: SuiteComparison[]; violations: Violation[];
    environment_differences: string[]; limits: string[]; seconds: number; base_image_id: string;
  } | null;
}

export interface Contract {
  setup: string[]; command: string; expected_error: string; regression: string[]; acceptance: string[];
  folder: string; timeout_seconds: number;
}

export interface Detail {
  summary: Summary;
  stages: { name: StageName; state: StageState }[];
  agents: { agent: string; turns: number; retries: number; input_tokens: number; output_tokens: number; seconds: number }[];
  sandboxes: Sandbox[];
  containers_at_once: number | null;
  running_commands: { execution_id: string; command: string; since: string }[];
  accepted_repair: string | null;
  last_seq: number;
  investigation: {
    id: string; repo: string; notes: string[]; contract: Contract | null; contract_sha256: string; given: string[];
    snapshot_sha256: string; runs: Run[]; comparison: Comparison | null; hypotheses: HypothesisState[];
    experiments: ExperimentState[]; experiments_note: string;
    diagnosis: {
      outcome: string; reason: string;
      claim: { explanation: string; hypothesis_id: string | null; evidence: string[] } | null;
    } | null;
    repairs: RepairState[];
    repair_outcome: { outcome: string; reason: string; candidate_id: string; attempts: number } | null;
    repairs_note: string;
    conclusion: { outcome: string; reason: string; limits: string[] } | null;
  };
}

export interface OutputPart { id: string; first_line: number; total_lines: number; lines: string[] }
export interface PatchPart {
  candidate_id: string; text: string; altered: boolean; sha256: string; downloadable: boolean;
  needs_acknowledgement: boolean;
}

export interface Tool { available: boolean; version: string; problem: string }
export interface Model { name: string; size_bytes: number; parameters: string; quantization: string; tools: boolean | null }
export interface Diagnostics {
  newcomer: string; python: string; system: string; database: string;
  docker: Tool & { memory_mb: number | null; image_ready: boolean };
  git: Tool;
  ollama: Tool & { url: string; models: Model[]; cloud_models: number };
}

export interface RepositoryReport {
  name: string; files: number; warnings: string[]; languages: string[]; setup: string[] | null;
  setup_note: string; regression: string[];
}

export interface Budgets {
  max_experiments: number; max_observations: number; experiment_seconds: number; max_minutes: number;
  max_rounds: number; max_tokens: number; max_repairs: number; at_once: number; cpus: number;
  memory_mb: number | null; disk_mb: number;
}
export interface NewInvestigation {
  path: string; folder: string; mode: Mode; command: string; setup: string[] | null; expected_error: string;
  regression: string[] | null; acceptance: string[]; timeout_seconds: number; model: string | null; budgets: Budgets;
}
