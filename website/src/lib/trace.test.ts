import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { RecordedName } from "../../record.ts";
import { convert, RECORDED, recordPath } from "../../record.ts";
import { recordedTraces } from "../data/recorded";
import { sampleTrace as trace } from "../data/sample";
import file from "../data/sample-investigation.json";
import { keyMoments, momentAt, parseDiff, parseTrace } from "./trace";

const last = trace.events.length - 1;
const indexOf = (title: string) => trace.events.findIndex((event) => event.title.startsWith(title));
const statuses = (index: number) =>
  Object.fromEntries(momentAt(trace, index).hypotheses.map((item) => [item.hypothesis.id, item.status]));
const progress = (index: number) => momentAt(trace, index).experiments.map((item) => item.progress);

describe("parseTrace", () => {
  it.each([
    ["an unknown schema", { schema: "other/1" }, "schema"],
    ["an unknown kind", { kind: "real" }, "kind"],
    ["no events", { events: [] }, "events"],
    ["events out of order", { events: [...file.events].reverse() }, "earlier"],
    ["an experiment without its hypothesis", { hypotheses: file.hypotheses.slice(0, 2) }, "unknown hypothesis"],
    ["an event without its experiment", { experiments: file.experiments.slice(0, 3) }, "unknown experiment"],
    ["an event without its check", { verification: null }, "unknown check"],
  ])("refuses %s", (_, change, message) => {
    expect(() => parseTrace({ ...file, ...change })).toThrow(message);
  });

  it("accepts an investigation that ended without a repair", () => {
    const events = file.events.filter((event) => event.phase === "reproduce" || event.phase === "diagnose");
    const short = parseTrace({ ...file, events, repair: null, verification: null });
    expect(momentAt(short, 999)).toMatchObject({ finished: true, patchReady: false, checks: [] });
  });
});

describe("the sample", () => {
  it("is labeled as a sample", () => {
    expect(trace.kind).toBe("sample");
    expect(trace.notice).toContain("not a recorded run");
  });

  it("never runs two experiments in one container at a time", () => {
    for (const a of trace.experiments) {
      for (const b of trace.experiments) {
        if (a.id < b.id && a.slot === b.slot) {
          expect(a.finishedAt <= b.startedAt || b.finishedAt <= a.startedAt).toBe(true);
        }
      }
    }
  });

  it("finishes each experiment at the time its event says", () => {
    for (const event of trace.events.filter((item) => item.experimentId)) {
      expect(trace.experiments.find((item) => item.id === event.experimentId)?.finishedAt).toBe(event.at);
    }
  });
});

describe("momentAt", () => {
  it("shows nothing before it happened", () => {
    expect(momentAt(trace, 0)).toMatchObject({ hypotheses: [], checks: [], patchReady: false, finished: false });
    expect(progress(0)).toEqual(["hidden", "hidden", "hidden", "hidden"]);
  });

  it("queues an experiment until a container is free", () => {
    expect(progress(indexOf("Round 1"))).toEqual(["running", "running", "queued", "hidden"]);
    expect(progress(indexOf("exp2"))).toEqual(["running", "finished", "running", "hidden"]);
  });

  it("updates hypotheses as results arrive", () => {
    expect(statuses(indexOf("exp3"))).toEqual({ H1: "proposed", H2: "weakened", H3: "supported" });
    expect(statuses(last)).toEqual({ H1: "weakened", H2: "weakened", H3: "repair_verified" });
  });

  it("stays inside the trace", () => {
    expect(momentAt(trace, -5).event).toBe(trace.events[0]);
    expect(momentAt(trace, 999).finished).toBe(true);
  });
});

describe("keyMoments", () => {
  it("stops once per group of similar events, and at the end", () => {
    const moments = keyMoments(trace);
    const types = moments.map((index) => trace.events[index]?.type);
    expect(types.every((type, position) => type !== types[position + 1])).toBe(true);
    expect(new Set(types)).toEqual(new Set(trace.events.map((event) => event.type)));
    expect(moments.at(-1)).toBe(last);
    expect(moments.length).toBeLessThan(trace.events.length * 0.6);
  });
});

describe("parseDiff", () => {
  it("numbers the lines of the sample patch", () => {
    const lines = parseDiff(trace.repair?.patch ?? "");
    expect(lines.filter((line) => line.kind === "file")).toHaveLength(3);
    expect(lines.find((line) => line.kind === "removed")).toMatchObject({ before: 3 });
    expect(lines.find((line) => line.kind === "added")).toMatchObject({ after: 3 });
    expect(lines.at(-1)).toMatchObject({ kind: "context", text: "}", before: 5, after: 5 });
  });
});

describe("the recorded runs", () => {
  const names = Object.keys(RECORDED) as RecordedName[];

  it.each(names)("%s is what its saved record says", (name) => {
    const converted = convert(JSON.parse(readFileSync(recordPath(name), "utf8")), name);
    const shown = recordedTraces.find((item) => item.project.name === name);
    expect(shown).toEqual(parseTrace(JSON.parse(JSON.stringify(converted))));
    expect(shown?.kind).toBe("recorded");
  });

  it("never call a development rerun a success, or an unverified patch verified", () => {
    const [humanize, listmonk, graphql] = recordedTraces;
    expect(humanize?.notice).toContain("not an independent success");
    expect(humanize?.verification).toMatchObject({ verdict: "verified", kept: { before: 744, after: 744 } });
    expect(listmonk?.notice).toContain("breaks with mcp 1.30.0");
    expect(graphql?.notice).toContain("wrong patch");
    for (const item of [listmonk, graphql]) {
      expect(item?.verification?.verdict).toBe("target_resolved");
      expect(JSON.stringify(item?.events.map((event) => event.status))).not.toContain("repair_verified");
    }
  });
});
