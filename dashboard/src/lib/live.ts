import { createContext, useContext, useEffect, useRef, useState } from "react";
import type { EventLine, Job } from "./types";

export interface Live {
  /** undefined until the server has said it. */
  job: Job | null | undefined;
  connected: boolean;
  /** How often the server answered, but not with a stream. After a restart, the old cookie is refused. */
  refused: number;
  records: EventLine[];
  /** The last event of the investigation has arrived. */
  complete: boolean;
}

const NOTHING: Live = { job: undefined, connected: false, refused: 0, records: [], complete: false };
const RETRY_MS = 3000;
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
    let source: EventSource;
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
    const connect = () => {
      const query = new URLSearchParams();
      if (investigation) {
        query.set("investigation", investigation);
        query.set("after", String(waiting.at(-1)?.seq ?? live.records.at(-1)?.seq ?? 0));
      }
      source = new EventSource(`/api/stream?${query}`);
      source.onopen = () => show({ connected: true });
      source.addEventListener("job", (event) => {
        job.current = JSON.parse(event.data) as Job | null;
        show({ job: job.current });
      });
      source.addEventListener("record", (event) => {
        waiting.push(JSON.parse(event.data) as EventLine);
        show({});
      });
      source.addEventListener("complete", () => show({ complete: true }));
      source.onerror = () => {
        show({ connected: false });
        // The browser reconnects by itself, but not after an answer such as 401.
        if (source.readyState === EventSource.CLOSED) {
          show({ refused: live.refused + 1 });
          retry = setTimeout(connect, RETRY_MS);
        }
      };
    };
    connect();
    return () => { source.close(); clearTimeout(retry); clearTimeout(gather); };
  }, [investigation]);

  return state.of === investigation ? state.live : { ...NOTHING, job: state.live.job, connected: state.live.connected, refused: state.live.refused };
}

export const LiveContext = createContext<Live>(NOTHING);
export const useLive = () => useContext(LiveContext);
