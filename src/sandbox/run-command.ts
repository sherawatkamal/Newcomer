import { readEntries, snapshotRepo } from "../repo/snapshot.ts";
import { tarStream } from "../repo/tar.ts";
import { createSandbox, removeExpiredContainers } from "./docker.ts";
import { ensureImage } from "./image.ts";
import type { ExecOptions, ExecResult, SandboxLimits } from "./types.ts";

export interface RunCommandOptions extends ExecOptions {
  path: string;
  command: string;
  limits: SandboxLimits;
  log: (message: string) => void;
}

/** Copies a repo into a fresh container, runs one command, and cleans up. */
export async function runCommandInSandbox(options: RunCommandOptions): Promise<ExecResult> {
  const { path, command, limits, log, signal } = options;
  const snapshot = await snapshotRepo(path);
  for (const warning of snapshot.warnings) log(`Note: ${warning}`);

  const image = await ensureImage(log, signal);
  for (const name of await removeExpiredContainers(signal)) log(`Removed leftover container ${name}`);

  const sandbox = await createSandbox(image, limits, signal);
  log(`Container ${sandbox.name} started`);
  try {
    await sandbox.copyIn(tarStream(readEntries(snapshot)), signal);
    log(`Copied ${snapshot.files.length} tracked files`);
    return await sandbox.exec(command, options);
  } finally {
    await sandbox.dispose();
    log(`Container ${sandbox.name} removed`);
  }
}
