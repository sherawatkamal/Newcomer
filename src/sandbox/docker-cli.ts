import { spawn } from "node:child_process";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { UserError } from "../errors.ts";
import type { OutputStream } from "./types.ts";

const MAX_CAPTURE = 1024 * 1024;

export interface DockerOptions {
  input?: AsyncIterable<Buffer> | undefined;
  signal?: AbortSignal | undefined;
  timeoutMs?: number | undefined;
  onOutput?: ((text: string, stream: OutputStream) => void | Promise<void>) | undefined;
}

export interface DockerResult {
  exitCode: number | null;
  timedOut: boolean;
  stdout: string;
  stderr: string;
  truncated: boolean;
}

/** Runs the docker CLI. Rejects if aborted; otherwise reports the exit code. */
export async function docker(args: string[], options: DockerOptions = {}): Promise<DockerResult> {
  const { signal, timeoutMs } = options;
  signal?.throwIfAborted();

  const child = spawn("docker", args, {
    stdio: ["pipe", "pipe", "pipe"],
    // Own process group: Ctrl+C in the terminal must reach only FirstRun, which
    // then shuts docker down in the right order.
    detached: true,
  });
  const exited = new Promise<number | null>((resolve, reject) => {
    child.once("error", (error: NodeJS.ErrnoException) =>
      reject(error.code === "ENOENT" ? new UserError("Docker is not installed, or not on your PATH.") : error),
    );
    child.once("close", (code) => resolve(code));
  });

  let timedOut = false;
  const kill = () => child.kill("SIGKILL");
  const timer =
    timeoutMs === undefined
      ? undefined
      : setTimeout(() => {
          timedOut = true;
          kill();
        }, timeoutMs);
  signal?.addEventListener("abort", kill, { once: true });

  let truncated = false;
  const read = async (stream: Readable, name: OutputStream): Promise<string> => {
    let kept = "";
    stream.setEncoding("utf8");
    for await (const chunk of stream) {
      const text = String(chunk);
      if (kept.length < MAX_CAPTURE) kept += text.slice(0, MAX_CAPTURE - kept.length);
      if (kept.length === MAX_CAPTURE) truncated = true;
      await options.onOutput?.(text, name);
    }
    return kept;
  };

  try {
    const send = options.input
      ? pipeline(Readable.from(options.input), child.stdin).then(() => undefined, (error: Error) => error)
      : Promise.resolve(void child.stdin.on("error", () => {}).end());
    const [exitCode, stdout, stderr, inputError] = await Promise.all([
      exited,
      read(child.stdout, "stdout"),
      read(child.stderr, "stderr"),
      send,
    ]);
    signal?.throwIfAborted();
    // EPIPE only means docker quit early; its own exit code explains why.
    if (inputError && (inputError as NodeJS.ErrnoException).code !== "EPIPE") throw inputError;
    return { exitCode: timedOut ? null : exitCode, timedOut, stdout, stderr, truncated };
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", kill);
    kill();
  }
}

/** Like docker(), but any failure is an error. Returns trimmed stdout. */
export async function dockerOk(args: string[], options: DockerOptions = {}): Promise<string> {
  const result = await docker(args, options);
  if (result.exitCode === 0) return result.stdout.trim();
  const detail = result.timedOut ? "timed out" : result.stderr.trim() || `exit code ${result.exitCode}`;
  if (/cannot connect to the docker daemon|failed to connect to the docker api/i.test(detail)) {
    throw new UserError("Docker is installed but not running. Start it and try again.");
  }
  throw new Error(`docker ${args[0]} failed: ${detail}`);
}
