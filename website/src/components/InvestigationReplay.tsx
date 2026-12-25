/** Replays an investigation file. It runs nothing: everything shown comes from the file.
 *
 *    <InvestigationReplay trace={parseTrace(json)} />
 */
import { Pause, Play, RotateCcw, StepBack, StepForward } from "lucide-react";
import * as m from "motion/react-m";
import type { KeyboardEvent, ReactNode } from "react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { Moment, Phase, Trace } from "../lib/trace";
import { momentAt, PHASES } from "../lib/trace";
import {
  CheckList, ContainerTimeline, DiffView, Empty, ExperimentList, HypothesisList, TestTable, VerdictLabel,
} from "./investigation";
import { SPEEDS, useReplay } from "./useReplay";

const TABS = ["Hypotheses", "Experiments", "Patch", "Verification"] as const;
type Tab = (typeof TABS)[number];

/** The tab that shows what an event changed. */
function tabFor({ event }: Moment): Tab {
  if (event.phase === "repair") return "Patch";
  if (event.phase === "verify") return "Verification";
  return event.type === "round_started" || event.type === "experiment_finished" ? "Experiments" : "Hypotheses";
}

export function InvestigationReplay({ trace }: { trace: Trace }) {
  const replay = useReplay(trace.events.length);
  const moment = useMemo(() => momentAt(trace, replay.index), [trace, replay.index]);
  /** null: follow the replay. Choosing a tab stops that, until a restart. */
  const [chosen, setChosen] = useState<Tab | null>(null);
  const tab = chosen ?? tabFor(moment);

  return (
    <div className="overflow-hidden rounded-lg border border-line bg-panel">
      <p className="border-b border-warn/30 bg-warn/10 px-4 py-2.5 text-sm md:px-5">
        <strong className="font-semibold text-warn">{trace.kind === "sample" ? "Sample trace" : "Recorded run"}</strong>
        <span className="ml-2 text-soft">{trace.notice}</span>
      </p>

      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-line px-4 py-3 md:px-5">
        <p className="font-mono text-[13px]">
          {trace.project.name} <span className="text-faint">$</span> {trace.contract.command}
        </p>
        <PhaseTrack current={moment.event.phase} finished={moment.finished} />
      </div>

      <Controls
        replay={{ ...replay, restart: () => { setChosen(null); replay.restart(); } }}
        moment={moment}
        total={trace.events.at(-1)?.at ?? 0}
      />

      <div className="grid md:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <EventLog trace={trace} index={replay.index} />
        <Tabs selected={tab} onSelect={setChosen}>
          <TabContent tab={tab} trace={trace} moment={moment} />
        </Tabs>
      </div>
    </div>
  );
}

function PhaseTrack({ current, finished }: { current: Phase; finished: boolean }) {
  const position = PHASES.indexOf(current);
  return (
    <ol className="flex flex-wrap gap-x-4 gap-y-1 text-[13px]">
      {PHASES.map((phase, index) => {
        const active = index === position && !finished;
        return (
          <li
            key={phase}
            aria-current={active ? "step" : undefined}
            className={`border-b-2 pb-0.5 capitalize ${
              active ? "border-model text-ink" : index < position || finished ? "border-code text-soft" : "border-line text-faint"
            }`}
          >
            {phase}
          </li>
        );
      })}
    </ol>
  );
}

function Controls({ replay, moment, total }: { replay: ReturnType<typeof useReplay>; moment: Moment; total: number }) {
  const icon = "flex size-11 items-center justify-center rounded-md border border-line-strong hover:border-soft disabled:opacity-40";
  return (
    <div role="group" aria-label="Replay controls" className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3 md:px-5">
      <button
        type="button"
        onClick={replay.toggle}
        className="flex h-11 min-w-28 items-center justify-center gap-2 rounded-md bg-model px-4 font-medium text-ground hover:bg-[#8fb6ff]"
      >
        {replay.playing ? <Pause aria-hidden className="size-4" /> : <Play aria-hidden className="size-4" />}
        {replay.playing ? "Pause" : moment.finished ? "Replay" : "Play"}
      </button>
      <button type="button" className={icon} aria-label="Previous event" disabled={replay.index === 0} onClick={() => replay.goTo(replay.index - 1)}>
        <StepBack aria-hidden className="size-4" />
      </button>
      <button type="button" className={icon} aria-label="Next event" disabled={moment.finished} onClick={() => replay.goTo(replay.index + 1)}>
        <StepForward aria-hidden className="size-4" />
      </button>
      <button type="button" className={icon} aria-label="Restart" onClick={replay.restart}>
        <RotateCcw aria-hidden className="size-4" />
      </button>
      <input
        type="range"
        min={0}
        max={replay.last}
        value={replay.index}
        onChange={(event) => replay.goTo(Number(event.target.value))}
        aria-label="Position in the investigation"
        aria-valuetext={`Event ${replay.index + 1} of ${replay.last + 1}: ${moment.event.title}`}
        className="order-last h-11 w-full accent-model md:order-none md:mx-2 md:w-auto md:flex-1"
      />
      <span className="ml-auto font-mono text-[13px] tabular-nums text-soft">{moment.event.at} / {total} s</span>
      <label className="flex items-center gap-2 text-[13px] text-soft">
        Speed
        <select
          value={replay.speed}
          onChange={(event) => replay.setSpeed(SPEEDS.find((speed) => speed === Number(event.target.value)) ?? 1)}
          className="h-11 rounded-md border border-line-strong bg-panel px-2 text-ink"
        >
          {SPEEDS.map((speed) => <option key={speed} value={speed}>{speed}×</option>)}
        </select>
      </label>
    </div>
  );
}

function EventLog({ trace, index }: { trace: Trace; index: number }) {
  const box = useRef<HTMLOListElement>(null);
  // Scroll the list only. scrollIntoView would move the whole page.
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [index]);

  const current = trace.events[index];
  return (
    <div className="border-b border-line md:border-b-0 md:border-r">
      <p role="status" className="sr-only">{current?.title}</p>
      {/* Focusable, so that the keyboard can scroll it. */}
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
      <ol ref={box} tabIndex={0} aria-label="Events so far" className="h-64 overflow-y-auto px-4 py-4 md:h-[34rem] md:px-5">
        {trace.events.slice(0, index + 1).map((event, position) => (
          <m.li
            key={position}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.25 }}
            className="grid grid-cols-[2.75rem_0.75rem_1fr] gap-x-2 pb-4"
          >
            <span className="text-right font-mono text-xs leading-6 tabular-nums text-faint">{event.at} s</span>
            <span
              aria-hidden
              className={`mt-2 size-2 ${event.actor === "model" ? "rounded-full bg-mark-model" : "rounded-[2px] bg-mark-code"}`}
            />
            <div>
              <p className={`text-sm leading-6 ${position === index ? "font-medium text-ink" : "text-soft"}`}>
                <span className="sr-only">{event.actor === "model" ? "Model: " : "Code: "}</span>
                {event.title}
              </p>
              <p className="text-[13px] leading-5 text-soft">{event.detail}</p>
            </div>
          </m.li>
        ))}
      </ol>
    </div>
  );
}

function Tabs({ selected, onSelect, children }: { selected: Tab; onSelect: (tab: Tab) => void; children: ReactNode }) {
  const id = useId();
  const buttons = useRef<Partial<Record<Tab, HTMLButtonElement | null>>>({});

  function onKeyDown(event: KeyboardEvent) {
    const position = TABS.indexOf(selected);
    const target = {
      ArrowRight: (position + 1) % TABS.length,
      ArrowLeft: (position - 1 + TABS.length) % TABS.length,
      Home: 0,
      End: TABS.length - 1,
    }[event.key];
    const next = target === undefined ? undefined : TABS[target];
    if (!next) return;
    event.preventDefault();
    onSelect(next);
    buttons.current[next]?.focus();
  }

  return (
    <div className="min-w-0">
      <div role="tablist" aria-label="Details" className="flex overflow-x-auto border-b border-line px-1 md:px-2">
        {TABS.map((tab) => (
          <button
            key={tab}
            ref={(element) => { buttons.current[tab] = element; }}
            type="button"
            role="tab"
            id={`${id}-${tab}`}
            aria-selected={tab === selected}
            aria-controls={`${id}-panel`}
            tabIndex={tab === selected ? 0 : -1}
            onClick={() => onSelect(tab)}
            onKeyDown={onKeyDown}
            className={`-mb-px min-h-11 border-b-2 px-2.5 text-[13px] -outline-offset-2 sm:px-3 sm:text-sm ${
              tab === selected ? "border-model text-ink" : "border-transparent text-soft hover:text-ink"
            }`}
          >
            {tab}
          </button>
        ))}
      </div>
      {/* The panel scrolls, so it must be reachable with the keyboard. */}
      <div
        role="tabpanel"
        id={`${id}-panel`}
        aria-labelledby={`${id}-${selected}`}
        tabIndex={0}
        className="h-[31rem] overflow-y-auto p-4 -outline-offset-2 md:p-5"
      >
        {children}
      </div>
    </div>
  );
}

function TabContent({ tab, trace, moment }: { tab: Tab; trace: Trace; moment: Moment }) {
  if (tab === "Hypotheses") {
    return moment.hypotheses.length > 0 ? (
      <HypothesisList moment={moment} />
    ) : (
      <Empty>No hypotheses yet. The failure must be reproduced first.</Empty>
    );
  }
  if (tab === "Experiments") {
    return moment.experiments.some(({ progress }) => progress !== "hidden") ? (
      <>
        <ContainerTimeline trace={trace} moment={moment} />
        <div className="mt-4 border-t border-line"><ExperimentList moment={moment} /></div>
      </>
    ) : (
      <Empty>No experiments yet. They need competing hypotheses.</Empty>
    );
  }
  if (tab === "Patch") {
    return moment.patchReady && trace.repair ? (
      <>
        <p className="mb-4 text-sm text-soft">{trace.repair.explanation}</p>
        <DiffView patch={trace.repair.patch} />
      </>
    ) : (
      <Empty>No patch yet. A cause must be confirmed first.</Empty>
    );
  }
  if (moment.checks.length === 0 || !trace.verification) {
    return <Empty>Nothing to verify yet. This starts with a patch.</Empty>;
  }
  return (
    <>
      <CheckList moment={moment} />
      {moment.finished && (
        <div className="mt-6 border-t border-line pt-5">
          <VerdictLabel verdict={trace.verification.verdict} />
          <p className="mb-5 mt-1 text-sm text-soft">{trace.verification.reason}</p>
          <TestTable trace={trace} />
        </div>
      )}
    </>
  );
}
