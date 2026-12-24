export interface SandboxLimits {
  cpus: number;
  memoryMb: number;
  processes: number;
  /** Checked every few seconds, so a fast writer can overshoot. */
  diskMb: number;
  /** The container stops itself after this long, even if FirstRun was killed. */
  lifetimeSeconds: number;
}

export const DEFAULT_LIMITS: SandboxLimits = {
  cpus: 2,
  memoryMb: 4096,
  processes: 512,
  diskMb: 8192,
  lifetimeSeconds: 3600,
};

export type OutputStream = "stdout" | "stderr";

export interface ExecOptions {
  timeoutMs: number;
  signal?: AbortSignal;
  /** Called as output arrives. A returned promise slows the reader down. */
  onOutput?: (text: string, stream: OutputStream) => void | Promise<void>;
}

export interface ExecResult {
  /** null when the command was stopped before it finished. */
  exitCode: number | null;
  stoppedBy: "timeout" | "disk-limit" | null;
  stdout: string;
  stderr: string;
  /** True if stdout or stderr was too long to keep in full. */
  truncated: boolean;
  durationMs: number;
}

export interface Sandbox {
  readonly name: string;
  /** Unpacks a tar stream into the repo folder. */
  copyIn(tar: AsyncIterable<Buffer>, signal?: AbortSignal): Promise<void>;
  /** After a timeout the command may still be running until dispose(). */
  exec(command: string, options: ExecOptions): Promise<ExecResult>;
  /** Removes the container and confirms it is gone. Safe to call twice. */
  dispose(): Promise<void>;
}
