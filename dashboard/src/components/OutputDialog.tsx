import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { investigationUrl, useGet } from "../lib/api";
import { count } from "../lib/format";
import type { OutputPart } from "../lib/types";
import { Button, Loading, Problem } from "./ui";

export interface Shown { id: string; command?: string }

/** A saved output with its line numbers. Long ones are shown in parts. */
export function OutputDialog({ investigation, shown, onClose }: { investigation: string; shown: Shown; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [first, setFirst] = useState<number | null>(null);
  const path = `${investigationUrl(investigation)}/outputs/${encodeURIComponent(shown.id)}${first ? `?first_line=${first}` : ""}` as const;
  const { data, error } = useGet<OutputPart>(path);

  useEffect(() => { dialog.current?.showModal(); }, []);

  const last = data ? data.first_line + data.lines.length - 1 : 0;
  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="output-title"
      className="m-auto h-[85vh] w-[min(70rem,94vw)] rounded-lg border border-line-strong bg-panel p-0 text-ink backdrop:bg-black/60"
    >
      <div className="flex h-full flex-col">
        <div className="flex items-start justify-between gap-4 border-b border-line px-4 py-3">
          <div className="min-w-0">
            <h2 id="output-title" className="font-semibold">Output of {shown.id}</h2>
            {shown.command && <p className="mt-0.5 font-mono text-xs text-soft [overflow-wrap:anywhere]">{shown.command}</p>}
          </div>
          <button type="button" aria-label="Close" onClick={() => dialog.current?.close()} className="flex size-9 shrink-0 items-center justify-center rounded hover:bg-raised">
            <X aria-hidden className="size-4" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto bg-ground p-4">
          {error && <Problem>{error.message}</Problem>}
          {!data && !error && <Loading />}
          {data && !data.total_lines && <p className="text-sm text-soft">The command printed nothing.</p>}
          {data && data.total_lines > 0 && (
            <pre className="font-mono text-xs leading-5">
              {data.lines.map((line, index) => (
                <div key={index} className="grid grid-cols-[3.5rem_1fr]">
                  <span aria-hidden className="select-none pr-4 text-right text-faint">{data.first_line + index}</span>
                  <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{line}</span>
                </div>
              ))}
            </pre>
          )}
        </div>
        {data && data.total_lines > data.lines.length && (
          <div className="flex items-center gap-3 border-t border-line px-4 py-2 text-[13px] text-soft">
            <span className="mr-auto">Lines {count(data.first_line)} to {count(last)} of {count(data.total_lines)}</span>
            <Button disabled={data.first_line === 1} onClick={() => setFirst(Math.max(1, data.first_line - 1000))}>Earlier</Button>
            <Button disabled={last >= data.total_lines} onClick={() => setFirst(last + 1)}>Later</Button>
          </div>
        )}
      </div>
    </dialog>
  );
}
