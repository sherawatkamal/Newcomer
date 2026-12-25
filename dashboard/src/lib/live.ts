import { createContext, useContext, useEffect, useRef, useState } from "react";
import { send } from "./key";
import type { Message } from "./sse";
import { readEvents } from "./sse";
import type { EventLine, Job } from "./types";

export interface Live {
  /** undefined until the server has said it. */
  job: Job | null | undefined;
  connected: boolean;
  /** How often the server answered, but not with a stream. After a restart, the old key is refused. */
  refused: number;
  records: EventLine[];
  /** The last event of the investigation has arrived. */
  complete: boolean;
}

const NOTHING: Live = { job: undefined, connected: false, refused: 0, records: [], complete: false };
const RETRY_MS = 1000;
const REFUSED_MS = 3000;
const GATHER_MS = 60;

/** Adds what is new, in order. After a reconnect, the server may send an event again. */
export function addRecords(known: EventLine[], arrived: EventLine[]): EventLine[] {
  const last = known.at(-1)?.seq ?? 0;
  const fresh = arrived.filter((event, index) => event.seq > (arrived[index - 1]?.seq ?? 0) && event.seq > last);
  return fresh.length ? [...known, ...fresh] : known;
}

/** One connection for the whole page: the active job, and the events of the investigation that is shown. */
export function useLiveConnection(investigation: string | null): Live {
  const [state, setState] = useState<{ of: string | null; live: Live }>({ of: investigation, live: NOTHING });
  const job = useRef<Job | null | undefined>(undefined);

  useEffect(() => {
    const control = new AbortController();
    let retry: ReturnType<typeof setTimeout> | undefined;
    let gather: ReturnType<typeof setTimeout> | undefined;
    let live: Live = { ...NOTHING, job: job.current };
    let waiting: EventLine[] = [];
    // Events arrive one by one. Drawing them together keeps a long history fast.
    const show = (change: Partial<Live>) => {
      live = { ...live, ...change };
      gather ??= setTimeout(() => {
        gather = undefined;
        live = { ...live, records: addRecords(live.records, waiting) };
        waiting = [];
        setState({ of: investigation, live });
      }, GATHER_MS);
    };
    const take = ({ event, data }: Message) => {
      if (event === "job") {
        job.current = JSON.parse(data) as Job | null;
        show({ job: job.current });
      } else if (event === "record") {
        waiting.push(JSON.parse(data) as EventLine);
        show({});
      } else if (event === "complete") show({ complete: true });
    };
    const connect = async () => {
      const query = new URLSearchParams();
      if (investigation) {
        query.set("investigation", investigation);
        query.set("after", String(waiting.at(-1)?.seq ?? live.records.at(-1)?.seq ?? 0));
      }
      let refused = false;
      try {
        const answer = await send(`/api/stream?${query}`, { signal: control.signal });
        refused = !answer.ok;
        if (answer.ok && answer.body) {
          show({ connected: true });
          for await (const message of readEvents(answer.body)) take(message);
        }
      } catch { /* the connection was lost, or the page no longer needs it */ }
      if (control.signal.aborted) return;
      show({ connected: false, refused: live.refused + (refused ? 1 : 0) });
      retry = setTimeout(() => void connect(), refused ? REFUSED_MS : RETRY_MS);
    };
    void connect();
    return () => { control.abort(); clearTimeout(retry); clearTimeout(gather); };
  }, [investigation]);

  return state.of === investigation ? state.live : { ...NOTHING, job: state.live.job, connected: state.live.connected, refused: state.live.refused };
}

export const LiveContext = createContext<Live>(NOTHING);
export const useLive = () => useContext(LiveContext);
