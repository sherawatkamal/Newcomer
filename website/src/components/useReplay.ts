import { useEffect, useState } from "react";

export const SPEEDS = [1, 2, 5, 10] as const;
export type Speed = (typeof SPEEDS)[number];

/** Time per event at normal speed. Events are evenly paced, not in real time. */
const STEP_MS = 1600;
/** Time per stop of the short demonstration. */
export const QUICK_STEP_MS = 1000;

/** `stops`: the events that the short demonstration shows. The last must be the last event. */
export function useReplay(length: number, stops: number[]) {
  const last = length - 1;
  const [index, setIndex] = useState(0);
  const [wantsToPlay, setWantsToPlay] = useState(false);
  const [speed, setSpeed] = useState<Speed>(1);
  const [quick, setQuick] = useState(false);
  const playing = wantsToPlay && index < last;

  useEffect(() => {
    if (!playing) return;
    const next = quick ? (stops.find((stop) => stop > index) ?? last) : index + 1;
    const timer = setTimeout(() => setIndex(next), quick ? QUICK_STEP_MS : STEP_MS / speed);
    return () => clearTimeout(timer);
  }, [playing, index, speed, quick, stops, last]);

  function start(asQuick: boolean) {
    setQuick(asQuick);
    setIndex(0);
    setWantsToPlay(true);
  }

  return {
    index,
    last,
    playing,
    quick,
    speed,
    setSpeed(next: Speed) {
      setQuick(false);
      setSpeed(next);
    },
    goTo(next: number) {
      setQuick(false);
      setWantsToPlay(false);
      setIndex(Math.min(Math.max(next, 0), last));
    },
    restart: () => start(false),
    playQuick: () => start(true),
    toggle() {
      if (index >= last) start(false);
      else setWantsToPlay(!playing);
    },
  };
}
