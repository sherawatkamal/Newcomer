#!/usr/bin/env node
import { once } from "node:events";
import { constants } from "node:os";
import { parseArgs, stripVTControlCharacters } from "node:util";
import { UserError } from "./errors.ts";
import { runCommandInSandbox } from "./sandbox/run-command.ts";
import { DEFAULT_LIMITS } from "./sandbox/types.ts";

const USAGE = `Usage: firstrun <path> --run "<command>" [options]

Copies the git-tracked files of a repo into a fresh Docker container, runs one
command there, and removes the container.

Options:
  --run <command>      Command to run inside the container
  --timeout <seconds>  Stop the command after this long (default 600)
  --cpus <n>           CPU limit (default ${DEFAULT_LIMITS.cpus})
  --memory <MB>        Memory limit (default ${DEFAULT_LIMITS.memoryMb})
  --processes <n>      Process limit (default ${DEFAULT_LIMITS.processes})
  --disk <MB>          Disk limit, checked every few seconds (default ${DEFAULT_LIMITS.diskMb})
  -h, --help           Show this help`;

const EXIT_ERROR = 2;
const EXIT_TIMEOUT = 124;
const EXIT_DISK_LIMIT = 125;

async function main(): Promise<number> {
  const { values, positionals } = parseCommandLine();
  if (values.help) {
    console.log(USAGE);
    return 0;
  }
  const path = positionals[0];
  if (path === undefined || positionals.length > 1) throw new UserError(`Expected one path.\n\n${USAGE}`);
  if (!values.run) throw new UserError(`The README test isn't built yet. For now, pass --run.\n\n${USAGE}`);

  const timeoutSeconds = positiveNumber("--timeout", values.timeout, 600);
  const limits = {
    cpus: positiveNumber("--cpus", values.cpus, DEFAULT_LIMITS.cpus),
    memoryMb: positiveNumber("--memory", values.memory, DEFAULT_LIMITS.memoryMb),
    processes: positiveNumber("--processes", values.processes, DEFAULT_LIMITS.processes),
    diskMb: positiveNumber("--disk", values.disk, DEFAULT_LIMITS.diskMb),
    // Room for copying files in before the command's own clock starts.
    lifetimeSeconds: Math.ceil(timeoutSeconds) + 600,
  };

  const { signal, exitCode: signalExitCode } = stopOnSignals();
  try {
    const result = await runCommandInSandbox({
      path,
      command: values.run,
      limits,
      timeoutMs: timeoutSeconds * 1000,
      signal,
      log,
      onOutput: async (text, stream) => {
        // Untrusted output must not control the user's terminal.
        const clean = stripVTControlCharacters(text).replace(/[^\P{Cc}\n\r\t]/gu, "");
        if (!process[stream].write(clean)) await once(process[stream], "drain", { signal }).catch(() => {});
      },
    });
    if (result.stoppedBy === "timeout") log(`Stopped: the command ran longer than ${timeoutSeconds}s`);
    if (result.stoppedBy === "disk-limit") log(`Stopped: the container used more than ${limits.diskMb} MB of disk`);
    if (result.exitCode !== null) log(`Command exited with code ${result.exitCode}`);
    return result.exitCode ?? (result.stoppedBy === "timeout" ? EXIT_TIMEOUT : EXIT_DISK_LIMIT);
  } catch (error) {
    const stopped = signalExitCode();
    if (stopped !== undefined && error === signal.reason) return stopped;
    throw error;
  }
}

function parseCommandLine() {
  try {
    return parseArgs({
      allowPositionals: true,
      options: {
        run: { type: "string" },
        timeout: { type: "string" },
        cpus: { type: "string" },
        memory: { type: "string" },
        processes: { type: "string" },
        disk: { type: "string" },
        help: { type: "boolean", short: "h" },
      },
    });
  } catch (error) {
    throw new UserError(`${(error as Error).message}\n\n${USAGE}`);
  }
}

function positiveNumber(flag: string, value: string | undefined, fallback: number): number {
  if (value === undefined) return fallback;
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) throw new UserError(`${flag} must be a positive number, got "${value}".`);
  return number;
}

/** Turns Ctrl+C and friends into an abort, so cleanup code always gets to run. */
function stopOnSignals(): { signal: AbortSignal; exitCode: () => number | undefined } {
  const controller = new AbortController();
  let exitCode: number | undefined;
  const stop = (reason: string, code: number) => {
    if (exitCode !== undefined) return log("Still removing the container, please wait");
    exitCode = code;
    log(`${reason}: stopping and removing the container`);
    controller.abort(new Error(reason));
  };
  for (const name of ["SIGINT", "SIGTERM", "SIGHUP"] as const) {
    process.on(name, () => stop(name, 128 + constants.signals[name]));
  }
  // For example "firstrun ... | head": the reader is gone, so stop the run.
  process.stdout.on("error", () => exitCode ?? stop("Output closed", 128 + constants.signals.SIGPIPE));
  process.stderr.on("error", () => {});
  return { signal: controller.signal, exitCode: () => exitCode };
}

function log(message: string): void {
  process.stderr.write(`[firstrun] ${message}\n`);
}

try {
  process.exitCode = await main();
} catch (error) {
  log(error instanceof UserError ? error.message : String(error instanceof Error ? error.stack : error));
  process.exitCode = EXIT_ERROR;
}
