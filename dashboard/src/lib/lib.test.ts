import { expect, test } from "vitest";
import { eventStyle } from "../components/EventLog";
import { verdictStatus } from "../components/Evidence";
import { STATUS } from "../components/ui";
import { parseDiff } from "./diff";
import { duration } from "./format";
import { placeSandboxes } from "./lanes";
import { addRecords } from "./live";
import { theJob } from "../pages/Starting";
import { jobAddress, parseRoute } from "./router";
import type { EventLine, Job, Sandbox } from "./types";

const event = (seq: number): EventLine => ({ seq, at: "", type: "note", text: "" });
const sandbox = (label: string, start: number, end: number | null): Sandbox => ({
  container: label, label, kind: "experiment", started_at: new Date(start * 1000).toISOString(),
  ended_at: end === null ? null : new Date(end * 1000).toISOString(),
});

test("events that are sent again after a reconnect are shown once", () => {
  const known = [event(1), event(2)];
  expect(addRecords(known, [event(2), event(3)]).map((one) => one.seq)).toEqual([1, 2, 3]);
  expect(addRecords(known, [event(1)])).toBe(known);
});

test("a target that was only resolved never looks verified", () => {
  for (const verdict of ["target_resolved", "verified_without_regression_tests"]) expect(verdictStatus(verdict)).toBe("target_resolved");
  expect(STATUS.target_resolved.style).not.toContain("code");
  expect(STATUS.target_resolved.label).not.toMatch(/verified/i);
  expect(STATUS.target_resolved.Icon).not.toBe(STATUS.verified.Icon);
});

test("trouble with the model server stands out from the model's normal work", () => {
  expect(new Set(["model_replied", "model_retried", "model_failed", "run_started"].map(eventStyle)).size).toBe(4);
  expect(eventStyle("model_requested")).toBe(eventStyle("model_replied"));
});

test("every status has its own words", () => {
  const labels = Object.values(STATUS).map((one) => one.label);
  expect(new Set(labels).size).toBe(labels.length);
});

test("containers that ran at the same time get their own lanes", () => {
  const { placed, lanes, to } = placeSandboxes([sandbox("a", 0, 10), sandbox("b", 5, null), sandbox("c", 10, 12)], 20_000);
  expect(lanes).toBe(2);
  expect(placed.map((one) => one.lane)).toEqual([0, 1, 0]);
  expect(to).toBe(20_000);
});

test("a diff keeps its line numbers, also when code looks like a header", () => {
  const lines = parseDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -3,2 +3,2 @@\n--- old\n+new\n same\n");
  expect(lines.map((one) => one.kind)).toEqual(["file", "file", "file", "hunk", "removed", "added", "context"]);
  expect(lines[4]).toMatchObject({ text: "-- old", before: 3 });
  expect(lines[6]).toMatchObject({ before: 4, after: 4 });
});

test("addresses lead to pages", () => {
  expect(parseRoute("/history?status=verified")).toEqual({ page: "history" });
  expect(parseRoute("/investigations/inv-1/repairs/fix1")).toEqual({ page: "repair", id: "inv-1", candidate: "fix1" });
  expect(parseRoute("/nothing/here")).toEqual({ page: "missing" });
});

test("a second investigation never opens the one before it", () => {
  const job = (id: string, investigation_id: string | null, active: boolean): Job => ({
    id, investigation_id, active, state: active ? "running" : "finished", mode: "reproduce", repo: "demo", command: "make",
    model: null, started_at: "", message: "", lines: [],
  });
  // What the server says, in order, while the page waits for the job that it has just started.
  const seen = [job("a", "inv-1", false), job("b", null, true), job("b", "inv-2", true)].map((news) => theJob(news, "b"));
  expect(seen.map((one) => one && jobAddress(one))).toEqual([null, "/live/b", "/investigations/inv-2"]);
  expect(theJob(undefined, "b")).toBe(null);
  expect(theJob(null, "b")).toBe(null);
  expect(parseRoute("/live/b")).toEqual({ page: "live", job: "b" });
  expect(parseRoute("/live")).toEqual({ page: "missing" });
});

test("durations never show 60 seconds", () => {
  expect(duration(119.7)).toBe("2 min 0 s");
  expect(duration(3725)).toBe("1 h 2 min");
});
