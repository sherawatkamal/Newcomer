import { ArrowLeft, ArrowRight } from "lucide-react";
import * as m from "motion/react-m";
import { useState } from "react";
import { ActorKey, MaturityTag, Section } from "../components/ui";
import type { Maturity } from "../config/features";

interface Part {
  id: string;
  name: string;
  hint: string;
  actor: "model" | "code";
  maturity: Maturity;
  /** Position in the diagram: left, top, width, height, out of 1000 × 520. */
  box: [number, number, number, number];
  does: string;
  gets: string;
  cannot: string;
}

/** In the order in which an investigation reaches them. */
const PARTS: Part[] = [
  {
    id: "contract", name: "Contract", hint: "Fixed first", actor: "code", maturity: "implemented",
    box: [420, 222, 160, 84],
    does: "Holds the setup, the failing command, the expected error and the commands that must keep working.",
    gets: "Your command, and setup steps found in the project's files or given by you.",
    cannot: "Change once the investigation has started. No agent has a way to edit it.",
  },
  {
    id: "containers", name: "Isolated containers", hint: "A new one for every run", actor: "code", maturity: "implemented",
    box: [40, 412, 920, 84],
    does: "Run all project code: the reproduction, each experiment, and the verification.",
    gets: "Files tracked by Git. No host folders, environment variables or keys.",
    cannot: "Reach your computer's services or local network. They do have internet access, to install packages.",
  },
  {
    id: "diagnostic", name: "Diagnostic agent", hint: "Finds the cause", actor: "model", maturity: "beta",
    box: [40, 40, 310, 84],
    does: "Reads files and output, proposes competing hypotheses, and designs experiments with predictions.",
    gets: "The failure, the project's files on request, and the result of each experiment.",
    cannot: "Set a result or a status. Its claims are refused if no experiment backs them.",
  },
  {
    id: "controller", name: "Experiment controller", hint: "Runs and judges", actor: "code", maturity: "implemented",
    box: [40, 222, 310, 84],
    does: "Runs each experiment in its own container, two at a time, and compares the outcome with the prediction.",
    gets: "Proposed experiments, and the frozen contract.",
    cannot: "Prove a unique cause. Removing the failure is evidence, and it is reported that way.",
  },
  {
    id: "repair", name: "Repair agent", hint: "Writes a small patch", actor: "model", maturity: "development",
    box: [650, 40, 310, 84],
    does: "Turns the confirmed cause into the smallest change that lasts. Until it is ready, you can write the repair yourself.",
    gets: "The cause, the change that worked, and the reason if an earlier patch was rejected.",
    cannot: "Touch tests, their settings or CI files, or apply anything to your own files.",
  },
  {
    id: "verifier", name: "Verifier", hint: "Starts from scratch", actor: "code", maturity: "implemented",
    box: [650, 222, 310, 84],
    does: "Applies the patch in a clean container, repeats the setup, and compares every test it can with an unpatched run.",
    gets: "A patch, and the same frozen contract. No model takes part.",
    cannot: "Prove a patch correct. Tests can miss mistakes, so read the patch before you apply it.",
  },
];

interface Edge {
  from: string;
  to: string;
  path: string;
  label?: { text: string; x: number; y: number; anchor: "start" | "middle" | "end" };
}

const EDGES: Edge[] = [
  { from: "diagnostic", to: "controller", path: "M130 124V214", label: { text: "experiments", x: 118, y: 176, anchor: "end" } },
  { from: "controller", to: "diagnostic", path: "M240 222V132", label: { text: "results", x: 252, y: 176, anchor: "start" } },
  { from: "diagnostic", to: "repair", path: "M350 82H642", label: { text: "confirmed cause", x: 500, y: 70, anchor: "middle" } },
  { from: "repair", to: "verifier", path: "M760 124V214", label: { text: "patch", x: 748, y: 176, anchor: "end" } },
  { from: "verifier", to: "repair", path: "M870 222V132", label: { text: "verdict", x: 882, y: 176, anchor: "start" } },
  { from: "contract", to: "controller", path: "M420 264H358" },
  { from: "contract", to: "verifier", path: "M580 264H642" },
  { from: "controller", to: "containers", path: "M185 306V404", label: { text: "one change each", x: 197, y: 362, anchor: "start" } },
  { from: "verifier", to: "containers", path: "M815 306V404", label: { text: "clean run", x: 827, y: 362, anchor: "start" } },
];

const dot = (part: Part) => (part.actor === "model" ? "rounded-full bg-mark-model" : "rounded-[2px] bg-mark-code");

function PartButton({ part, selected, onSelect }: { part: Part; selected: boolean; onSelect: () => void }) {
  const color = selected
    ? part.actor === "model" ? "border-model bg-[#14213a]" : "border-code bg-[#0f2a2b]"
    : "border-line-strong bg-raised hover:border-soft";
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onSelect}
      className={`flex size-full min-h-14 flex-col justify-center rounded-md border px-3 text-left transition-colors ${color}`}
    >
      <span className="flex items-center gap-2 text-[15px] font-semibold leading-5">
        <span aria-hidden className={`size-2 shrink-0 ${dot(part)}`} /> {part.name}
      </span>
      <span className="pl-4 text-[13px] leading-5 text-soft">{part.hint}</span>
    </button>
  );
}

function Details({ part }: { part: Part }) {
  return (
    <m.div key={part.id} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.25 }}>
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="text-xl font-semibold">{part.name}</h3>
        <MaturityTag level={part.maturity} />
      </div>
      <dl className="mt-4 space-y-4 text-[15px]">
        {([["What it does", part.does], ["What it gets", part.gets], ["What it can't do", part.cannot]] as const).map(
          ([term, text]) => (
            <div key={term}>
              <dt className="text-[13px] text-faint">{term}</dt>
              <dd className="mt-0.5 text-soft">{text}</dd>
            </div>
          ),
        )}
      </dl>
    </m.div>
  );
}

export function Architecture() {
  const [index, setIndex] = useState(0);
  const selected = PARTS[index] as Part;
  const step = (by: number) => setIndex((index + by + PARTS.length) % PARTS.length);
  const stepStyle = "flex min-h-11 items-center gap-2 rounded-md border border-line-strong px-4 text-sm hover:border-soft";

  return (
    <Section
      id="how-it-works"
      title="AI proposes. Deterministic software executes and verifies."
      intro="The agents never run anything themselves. They hand proposals to ordinary code, which runs them, judges them and keeps the record. Select a part to see its limits."
    >
      <ActorKey />

      <div className="mt-8 hidden gap-10 lg:grid xl:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]">
        <div className="relative aspect-[1000/520] rounded-lg border border-line bg-panel">
          <svg viewBox="0 0 1000 520" className="absolute inset-0 size-full" aria-hidden>
            <defs>
              {["idle", "active"].map((name) => (
                <marker key={name} id={`arrow-${name}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto">
                  <path d="M0 0L8 4L0 8Z" className={name === "active" ? "fill-ink" : "fill-line-strong"} />
                </marker>
              ))}
            </defs>
            {EDGES.map((edge) => {
              const active = edge.from === selected.id || edge.to === selected.id;
              return (
                <g key={`${edge.from}-${edge.to}`}>
                  <path
                    d={edge.path}
                    fill="none"
                    strokeWidth={active ? 2 : 1.5}
                    markerEnd={`url(#arrow-${active ? "active" : "idle"})`}
                    className={`transition-colors ${active ? "stroke-ink" : "stroke-line-strong"}`}
                  />
                  {edge.label && (
                    <text x={edge.label.x} y={edge.label.y} textAnchor={edge.label.anchor} fontSize="16" className={active ? "fill-ink" : "fill-faint"}>
                      {edge.label.text}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>
          {PARTS.map((part, position) => {
            const [left, top, width, height] = part.box;
            return (
              <div
                key={part.id}
                className="absolute"
                style={{ left: `${left / 10}%`, top: `${top / 5.2}%`, width: `${width / 10}%`, height: `${height / 5.2}%` }}
              >
                <PartButton part={part} selected={position === index} onSelect={() => setIndex(position)} />
              </div>
            );
          })}
        </div>
        <div className="flex flex-col justify-between gap-6">
          <div aria-live="polite"><Details part={selected} /></div>
          <div className="flex items-center gap-3">
            <button type="button" className={stepStyle} onClick={() => step(-1)}><ArrowLeft aria-hidden className="size-4" /> Back</button>
            <button type="button" className={stepStyle} onClick={() => step(1)}>Next <ArrowRight aria-hidden className="size-4" /></button>
            <span className="text-sm tabular-nums text-faint">{index + 1} of {PARTS.length}</span>
          </div>
        </div>
      </div>

      <ol className="mt-8 space-y-3 lg:hidden">
        {PARTS.map((part, position) => (
          <li key={part.id}>
            <PartButton part={part} selected={position === index} onSelect={() => setIndex(position)} />
            {position === index && <div className="px-4 py-5"><Details part={part} /></div>}
          </li>
        ))}
      </ol>
    </Section>
  );
}
