import { Check, Copy, X } from "lucide-react";
import { useEffect, useState } from "react";

type State = "idle" | "copied" | "failed";

/** A command that works today, with a copy button. Don't use it for planned commands. */
export function CopyCommand({ command }: { command: string }) {
  const [state, setState] = useState<State>("idle");

  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(timer);
  }, [state]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setState("copied");
    } catch {
      setState("failed");
    }
  }

  const Icon = { idle: Copy, copied: Check, failed: X }[state];
  return (
    <div className="flex items-stretch rounded-md border border-line bg-ground">
      <pre className="min-w-0 flex-1 whitespace-pre-wrap px-4 py-3 font-mono text-[13px] leading-6 [overflow-wrap:anywhere]">
        <code>{command}</code>
      </pre>
      <button
        type="button"
        onClick={() => void copy()}
        aria-label={`Copy command: ${command}`}
        className="flex min-w-11 items-center justify-center border-l border-line px-3 text-soft transition-colors hover:text-ink"
      >
        <Icon aria-hidden className={`size-4 ${state === "copied" ? "text-code" : state === "failed" ? "text-fail" : ""}`} />
      </button>
      <span role="status" className="sr-only">
        {state === "copied" ? "Copied" : state === "failed" ? "Copying failed. Select the command instead." : ""}
      </span>
    </div>
  );
}
