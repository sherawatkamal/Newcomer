import { randomBytes } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import { docker, dockerOk } from "./docker-cli.ts";
import type { ExecOptions, ExecResult, Sandbox, SandboxLimits } from "./types.ts";

export const LABEL = "dev.firstrun.sandbox";
const EXPIRES_LABEL = "dev.firstrun.expires";
const DISK_CHECK_MS = 3_000;
const REMOVE_TIMEOUT_MS = 30_000;

/** What apt needs to unpack packages and switch to its own user. */
const CAPABILITIES = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"];

/** Docker copies proxy settings from the host's config unless they are set. */
const PROXY_VARIABLES = ["HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "NO_PROXY", "ALL_PROXY"];

export async function createSandbox(image: string, limits: SandboxLimits, signal?: AbortSignal): Promise<Sandbox> {
  signal?.throwIfAborted();
  // We choose the name, so the container can be removed even if creating it
  // fails halfway and docker never tells us its id.
  const name = `firstrun-${randomBytes(6).toString("hex")}`;
  const sandbox = new DockerSandbox(name, limits);
  const expires = Math.floor(Date.now() / 1000) + limits.lifetimeSeconds;
  try {
    // Not abortable: wait for docker to answer, then clean up if we were stopped.
    await dockerOk([
      "run", "--detach", "--rm", "--init", "--pull", "never",
      "--name", name,
      "--label", `${LABEL}=1`,
      "--label", `${EXPIRES_LABEL}=${expires}`,
      "--cap-drop", "ALL",
      ...CAPABILITIES.flatMap((capability) => ["--cap-add", capability]),
      "--security-opt", "no-new-privileges",
      "--cpus", String(limits.cpus),
      "--memory", `${limits.memoryMb}m`,
      "--memory-swap", `${limits.memoryMb}m`, // same as memory: no swap
      "--pids-limit", String(limits.processes),
      "--log-driver", "none",
      ...PROXY_VARIABLES.flatMap((key) => ["--env", `${key}=`, "--env", `${key.toLowerCase()}=`]),
      image,
      "sleep", String(limits.lifetimeSeconds),
    ], { timeoutMs: 60_000 });
    signal?.throwIfAborted();
    return sandbox;
  } catch (error) {
    await sandbox.dispose();
    throw error;
  }
}

class DockerSandbox implements Sandbox {
  readonly name: string;
  readonly #limits: SandboxLimits;
  #removal: Promise<void> | undefined;

  constructor(name: string, limits: SandboxLimits) {
    this.name = name;
    this.#limits = limits;
  }

  async copyIn(tar: AsyncIterable<Buffer>, signal?: AbortSignal): Promise<void> {
    // Unpacked by the container's own tar, so a bad archive can't touch the host.
    await dockerOk(["exec", "--interactive", this.name, "tar", "-x", "--no-same-owner", "-f", "-"], { input: tar, signal });
  }

  async exec(command: string, options: ExecOptions): Promise<ExecResult> {
    const started = performance.now();
    const diskFull = new AbortController();
    const finished = new AbortController();
    const signals = options.signal ? [options.signal, diskFull.signal] : [diskFull.signal];
    const watcher = this.#watchDisk(diskFull, finished.signal);

    // Kept here because an aborted docker() call doesn't return its output.
    const partial = { stdout: "", stderr: "" };
    try {
      const result = await docker(["exec", this.name, "bash", "-c", command], {
        timeoutMs: options.timeoutMs,
        signal: AbortSignal.any(signals),
        onOutput: (text, stream) => {
          partial[stream] = (partial[stream] + text).slice(-64 * 1024);
          return options.onOutput?.(text, stream);
        },
      });
      return {
        exitCode: result.exitCode,
        stoppedBy: result.timedOut ? "timeout" : null,
        stdout: result.stdout,
        stderr: result.stderr,
        truncated: result.truncated,
        durationMs: performance.now() - started,
      };
    } catch (error) {
      if (options.signal?.aborted || !diskFull.signal.aborted) throw error;
      return { exitCode: null, stoppedBy: "disk-limit", ...partial, truncated: true, durationMs: performance.now() - started };
    } finally {
      finished.abort();
      await watcher;
    }
  }

  dispose(): Promise<void> {
    return (this.#removal ??= removeContainer(this.name));
  }

  /** Docker has no disk limit that works everywhere, so check the size instead. */
  async #watchDisk(diskFull: AbortController, stop: AbortSignal): Promise<void> {
    while (!stop.aborted) {
      await sleep(DISK_CHECK_MS, undefined, { signal: stop }).catch(() => {});
      if (stop.aborted) return;
      const size = await docker(["container", "inspect", "--size", "--format", "{{.SizeRw}}", this.name], { signal: stop }).catch(() => undefined);
      if (size?.exitCode === 0 && Number(size.stdout) > this.#limits.diskMb * 1024 * 1024) diskFull.abort();
    }
  }
}

/** Removes a container and waits until docker agrees that it is gone. */
async function removeContainer(name: string): Promise<void> {
  const deadline = Date.now() + REMOVE_TIMEOUT_MS;
  let detail = "";
  do {
    const removed = await docker(["rm", "--force", "--volumes", name], { timeoutMs: REMOVE_TIMEOUT_MS });
    const check = await docker(["container", "inspect", "--format", "{{.State.Status}}", name], { timeoutMs: REMOVE_TIMEOUT_MS });
    if (check.exitCode !== 0 && /no such container/i.test(check.stderr)) return;
    detail = (removed.stderr || check.stderr || `still ${check.stdout}`).trim();
    await sleep(500);
  } while (Date.now() < deadline);
  throw new Error(`Could not remove container ${name}: ${detail}\nRemove it yourself with: docker rm -f ${name}`);
}

/** Removes leftovers from runs that were killed. Never touches live runs. */
export async function removeExpiredContainers(signal?: AbortSignal): Promise<string[]> {
  const listing = await dockerOk(
    ["ps", "--all", "--filter", `label=${LABEL}`, "--format", `{{.Names}} {{.Label "${EXPIRES_LABEL}"}}`],
    { signal },
  );
  const now = Date.now() / 1000;
  const expired = listing
    .split("\n")
    .map((line) => line.split(" "))
    .flatMap(([name, expires]) => (name && expires && Number(expires) < now ? [name] : []));
  await Promise.all(expired.map(removeContainer));
  return expired;
}
