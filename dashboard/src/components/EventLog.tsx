import { useEffect, useRef, useState } from "react";
import { investigationUrl, useGet } from "../lib/api";
import { clock, words } from "../lib/format";
import type { EventLine } from "../lib/types";
import { Empty, Problem } from "./ui";

/** Trouble with the model server must not look like its normal work. */
export const eventStyle = (type: string) =>
  type === "model_failed" ? "text-fail" : type === "model_retried" ? "text-warn" : type.startsWith("model_") ? "text-model" : "text-ink";

/** Every saved event, in order. Any of them can be opened to see what was recorded. */
export function EventLog({ investigation, records, following }: { investigation: string; records: EventLine[]; following: boolean }) {
  const [open, setOpen] = useState<number | null>(null);
  const box = useRef<HTMLOListElement>(null);
  const atEnd = useRef(true);
  useEffect(() => {
    if (following && atEnd.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [records.length, following]);
  if (!records.length) return <div className="p-4"><Empty>No events yet.</Empty></div>;
  return (
    <ol
      ref={box}
      onScroll={(event) => { const it = event.currentTarget; atEnd.current = it.scrollHeight - it.scrollTop - it.clientHeight < 40; }}
      className="max-h-[34rem] overflow-y-auto py-1"
    >
      {records.map((event) => (
        <li key={event.seq}>
          <button
            type="button"
            aria-expanded={open === event.seq}
            onClick={() => setOpen(open === event.seq ? null : event.seq)}
            className="grid w-full grid-cols-[4.2rem_1fr] gap-x-2 px-4 py-1.5 text-left text-[13px] hover:bg-raised"
          >
            <span className="font-mono text-xs leading-5 text-faint">{clock(event.at)}</span>
            <span className="min-w-0">
              <span className={eventStyle(event.type)}>{words(event.type)}</span>
              {event.text && <span className={`block text-xs text-soft [overflow-wrap:anywhere] ${open === event.seq ? "" : "line-clamp-2"}`}>{event.text}</span>}
            </span>
          </button>
          {open === event.seq && <EventData investigation={investigation} seq={event.seq} />}
        </li>
      ))}
    </ol>
  );
}

function EventData({ investigation, seq }: { investigation: string; seq: number }) {
  const { data, error } = useGet<{ data: unknown }>(`${investigationUrl(investigation)}/events/${seq}`);
  if (error) return <Problem>{error.message}</Problem>;
  return <pre className="mx-4 mb-2 max-h-80 overflow-auto whitespace-pre-wrap rounded bg-ground p-3 font-mono text-xs leading-5 text-soft [overflow-wrap:anywhere]">{data ? JSON.stringify(data.data, null, 2) : "Loading"}</pre>;
}
