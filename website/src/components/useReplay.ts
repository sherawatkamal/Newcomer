import { useCallback, useEffect, useState } from "react";

export const SPEEDS = [1, 2, 4] as const;
export type Speed = (typeof SPEEDS)[number];

/** Time per event at normal speed. Events are evenly paced, not in real time. */
const STEP_MS = 1600;

export function useReplay(length: number) {
  const last = length - 1;
  const [index, setIndex] = useState(0);
  const [wantsToPlay, setWantsToPlay] = useState(false);
  const [speed, setSpeed] = useState<Speed>(1);
  const playing = wantsToPlay && index < last;

  useEffect(() => {
    if (!playing) return;
    const timer = setTimeout(() => setIndex(index + 1), STEP_MS / speed);
    return () => clearTimeout(timer);
  }, [playing, index, speed]);

  const goTo = useCallback(
    (next: number) => {
      setWantsToPlay(false);
      setIndex(Math.min(Math.max(next, 0), last));
    },
    [last],
  );

  return {
    index,
    last,
    playing,
    speed,
    setSpeed,
    goTo,
    restart() {
      setIndex(0);
      setWantsToPlay(true);
    },
    toggle() {
      if (index >= last) setIndex(0);
      setWantsToPlay(!playing);
    },
  };
}
