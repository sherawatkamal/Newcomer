import type { DiffLine } from "../lib/diff";
import { parseDiff } from "../lib/diff";

const STYLE: Record<DiffLine["kind"], string> = {
  file: "text-faint", hunk: "text-model", added: "bg-code/12", removed: "bg-fail/12", context: "text-soft",
};
const SIGN: Record<DiffLine["kind"], string> = { file: "", hunk: "", added: "+", removed: "-", context: " " };

/** As on the public website. */
export function DiffView({ patch }: { patch: string }) {
  return (
    <pre className="overflow-hidden rounded-b-lg bg-ground py-2 font-mono text-xs leading-6">
      {parseDiff(patch).map((line, index) => (
        <div key={index} className={`grid grid-cols-[3rem_1.25rem_1fr] pr-3 ${STYLE[line.kind]}`}>
          <span aria-hidden className="select-none pr-2 text-right text-faint">{line.after ?? line.before ?? ""}</span>
          <span className={line.kind === "added" ? "text-code" : line.kind === "removed" ? "text-fail" : ""}>{SIGN[line.kind]}</span>
          <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{line.text}</span>
        </div>
      ))}
    </pre>
  );
}
