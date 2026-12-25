/** Replays an investigation file. It runs nothing: everything shown comes from the file.
 *
 *    <InvestigationReplay trace={parseTrace(json)} />
 */
import { FastForward, Maximize2, Minimize2, Pause, Play, RotateCcw, StepBack, StepForward } from "lucide-react";
import * as m from "motion/react-m";
import type { KeyboardEvent, ReactNode } from "react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { Moment, Phase, Trace } from "../lib/trace";
import { keyMoments, momentAt, PHASES } from "../lib/trace";
import {
  CheckList, ContainerTimeline, ContractView, DiffView, Empty, ExperimentList, HypothesisList, TestTable,
  VerdictLabel, VerdictPanel,
} from "./investigation";
import { QUICK_STEP_MS, SPEEDS, useReplay } from "./useReplay";

const TABS = ["Hypotheses", "Experiments", "Patch", "Verification"] as const;
type Tab = (typeof TABS)[number];

/** The names that the site uses for the phases of an investigation. */
const PHASE_NAMES: Record<Phase, string> = {
  reproduce: "Reproduce",
  diagnose: "Investigate",
  repair: "Repair",
  verify: "Verify",
};

/** The tab that shows what an event changed. */
function tabFor({ event }: Moment): Tab {
  if (event.phase === "repair") return "Patch";
  if (event.phase === "verify") return "Verification";
  return event.type === "round_started" || event.type === "experiment_finished" ? "Experiments" : "Hypotheses";
}

export function InvestigationReplay({ trace }: { trace: Trace }) {
  const stops = useMemo(() => keyMoments(trace), [trace]);
  const replay = useReplay(trace.events.length, stops);
  const moment = useMemo(() => momentAt(trace, replay.index), [trace, replay.index]);
  /** null: follow the replay. Choosing a tab stops that, until "Follow" or a restart. */
  const [chosen, setChosen] = useState<Tab | null>(null);
  const tab = chosen ?? tabFor(moment);

  const [expanded, setExpanded] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const expandButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (expanded) dialog.current?.showModal();
  }, [expanded]);
  function collapse() {
    setExpanded(false);
    // Back on the page, the button is a new element, so the browser can't return the focus itself.
    requestAnimationFrame(() => expandButton.current?.focus());
  }

  const following = (action: () => void) => () => { setChosen(null); action(); };
  const player = (
    <div className={`overflow-hidden bg-panel ${expanded ? "md:flex md:h-full md:flex-col" : "rounded-lg border border-line-strong"}`}>
      <p className="border-b border-warn/30 bg-warn/10 px-4 py-2.5 text-sm md:px-5">
        <strong className="font-semibold text-warn">{trace.kind === "sample" ? "Sample trace" : "Recorded run"}</strong>
        <span className="ml-2 text-soft">{trace.notice}</span>
      </p>

      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 border-b border-line px-4 py-2 md:px-5">
        <p className="min-w-0 font-mono text-[13px] [overflow-wrap:anywhere]">
          {trace.project.name} <span className="text-faint">$</span> {trace.contract.command}
        </p>
        {moment.finished && trace.verification && (
          <span className="hidden text-sm sm:inline"><VerdictLabel verdict={trace.verification.verdict} /></span>
        )}
        <div className="order-last w-full sm:order-none sm:ml-auto sm:w-auto">
          <PhaseTrack current={moment.event.phase} finished={moment.finished} />
        </div>
        <button
          ref={expandButton}
          type="button"
          onClick={expanded ? collapse : () => setExpanded(true)}
          className="-mr-2 ml-auto flex min-h-11 items-center gap-2 rounded-md px-2 text-sm text-soft transition-colors hover:text-ink sm:ml-0"
        >
          {expanded ? <Minimize2 aria-hidden className="size-4" /> : <Maximize2 aria-hidden className="size-4" />}
          {expanded ? "Close" : "Expand"}
        </button>
      </div>

      <Controls
        replay={{ ...replay, restart: following(replay.restart), playQuick: following(replay.playQuick) }}
        moment={moment}
        total={trace.events.at(-1)?.at ?? 0}
        quickSeconds={Math.round(((stops.length - 1) * QUICK_STEP_MS) / 1000)}
      />

      <div className={`grid md:grid-cols-[minmax(0,5fr)_minmax(0,8fr)] ${expanded ? "md:min-h-0 md:flex-1 md:grid-rows-[minmax(0,1fr)]" : ""}`}>
        {/* Quick changes would flood a screen reader, so only slow ones are announced. */}
        <EventLog trace={trace} index={replay.index} announce={!replay.playing || (!replay.quick && replay.speed === 1)} expanded={expanded} />
        <Tabs selected={tab} onSelect={setChosen} following={chosen === null} onFollow={() => setChosen(null)} expanded={expanded}>
          <TabContent tab={tab} trace={trace} moment={moment} />
        </Tabs>
      </div>
    </div>
  );

  if (!expanded) return player;
  return (
    <>
      <p className="rounded-lg border border-dashed border-line-strong px-4 py-24 text-center text-soft">The demo is open in the expanded view.</p>
      <dialog
        ref={dialog}
        aria-label="Investigation demo, expanded"
        onClose={collapse}
        className="m-0 h-dvh max-h-none w-screen max-w-none overflow-y-auto bg-panel text-ink md:overflow-hidden"
      >
        {player}
      </dialog>
    </>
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
            className={`border-b-2 pb-0.5 ${
              active ? "border-model text-ink" : index < position || finished ? "border-code text-soft" : "border-line text-faint"
            }`}
          >
            {PHASE_NAMES[phase]}
          </li>
        );
      })}
    </ol>
  );
}

function Controls({ replay, moment, total, quickSeconds }: {
  replay: ReturnType<typeof useReplay>;
  moment: Moment;
  total: number;
  quickSeconds: number;
}) {
  const icon = "flex size-11 items-center justify-center rounded-md border border-line-strong transition-colors hover:border-soft hover:bg-raised disabled:pointer-events-none disabled:opacity-40";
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
      <button
        type="button"
        onClick={replay.playQuick}
        className="flex h-11 items-center gap-2 rounded-md border border-line-strong px-4 text-sm font-medium transition-colors hover:border-soft hover:bg-raised"
      >
        <FastForward aria-hidden className="size-4" /> Quick demo <span className="font-normal text-soft">{quickSeconds} s</span>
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
      <div role="group" aria-label="Playback speed" className="flex rounded-md border border-line-strong">
        {SPEEDS.map((speed) => {
          const active = speed === replay.speed && !replay.quick;
          return (
            <button
              key={speed}
              type="button"
              aria-pressed={active}
              onClick={() => replay.setSpeed(speed)}
              className={`h-[2.625rem] min-w-10 px-2 text-[13px] tabular-nums transition-colors first:rounded-l-[5px] last:rounded-r-[5px] ${
                active ? "bg-ink font-semibold text-ground" : "text-soft hover:bg-raised hover:text-ink"
              }`}
            >
              {speed}x
            </button>
          );
        })}
      </div>
    </div>
  );
}

function EventLog({ trace, index, announce, expanded }: { trace: Trace; index: number; announce: boolean; expanded: boolean }) {
  const box = useRef<HTMLOListElement>(null);
  // Scroll the list only. scrollIntoView would move the whole page.
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [index]);

  const current = trace.events[index];
  return (
    <div className="min-h-0 border-b border-line md:border-b-0 md:border-r">
      <p role="status" className="sr-only">{announce ? current?.title : ""}</p>
      {/* Focusable, so that the keyboard can scroll it. */}
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
      <ol ref={box} tabIndex={0} aria-label="Events so far" className={`h-56 overflow-y-auto px-4 py-4 -outline-offset-2 md:px-5 ${expanded ? "md:h-full" : "md:h-[33rem]"}`}>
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

function Tabs({ selected, onSelect, following, onFollow, expanded, children }: {
  selected: Tab;
  onSelect: (tab: Tab) => void;
  following: boolean;
  onFollow: () => void;
  expanded: boolean;
  children: ReactNode;
}) {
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
    <div className="flex min-h-0 min-w-0 flex-col">
      <div className="flex flex-wrap items-center justify-between border-b border-line px-1 md:px-2">
      <div role="tablist" aria-label="Details" className="flex w-full justify-between sm:w-auto">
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
            className={`-mb-px min-h-11 border-b-2 px-1.5 text-[13px] -outline-offset-2 sm:px-3 sm:text-sm ${
              tab === selected ? "border-model text-ink" : "border-transparent text-soft hover:text-ink"
            }`}
          >
            {tab}
          </button>
        ))}
      </div>
      <button
        type="button"
        aria-pressed={following}
        onClick={() => (following ? onSelect(selected) : onFollow())}
        title="Switch to the tab that each event is about"
        className="flex min-h-11 items-center gap-2 px-2.5 text-[13px] text-soft -outline-offset-2 transition-colors hover:text-ink"
      >
        <span aria-hidden className={`size-2 rounded-full ${following ? "bg-model" : "border border-soft"}`} />
        {following ? "Following" : "Follow"}
      </button>
      </div>
      {/* The panel scrolls, so it must be reachable with the keyboard. */}
      <div
        role="tabpanel"
        id={`${id}-panel`}
        aria-labelledby={`${id}-${selected}`}
        tabIndex={0}
        className={`min-h-[24rem] overflow-y-auto p-4 -outline-offset-2 md:min-h-0 md:p-5 ${expanded ? "md:flex-1" : "md:h-[30.25rem]"}`}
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
      <ContractView trace={trace} />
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
      <Empty>No patch yet. It follows an intervention-validated diagnosis.</Empty>
    );
  }
  if (moment.checks.length === 0 || !trace.verification) {
    return <Empty>Nothing to verify yet. This starts with a patch.</Empty>;
  }
  return (
    <div className="space-y-6">
      {moment.finished && (
        <m.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
          <VerdictPanel trace={trace} />
        </m.div>
      )}
      <CheckList moment={moment} />
      {moment.finished && <div className="border-t border-line pt-5"><TestTable trace={trace} /></div>}
    </div>
  );
}
