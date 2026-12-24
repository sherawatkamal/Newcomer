import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { symlinkSync } from "node:fs";
import { join } from "node:path";
import { test, type TestContext } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { createSandbox, removeExpiredContainers } from "../../src/sandbox/docker.ts";
import { ensureImage } from "../../src/sandbox/image.ts";
import { DEFAULT_LIMITS } from "../../src/sandbox/types.ts";
import { git, tempDir, tempRepo, write } from "../helpers.ts";

const CLI = fileURLToPath(new URL("../../dist/cli.js", import.meta.url));
const dockerCli = (...args: string[]) => execFileSync("docker", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
const exists = (name: string) => dockerCli("ps", "--all", "--quiet", "--filter", `name=^/${name}$`) !== "";

interface Finished {
  code: number | null;
  stdout: string;
  stderr: string;
}

/** Runs the built CLI in its own process group, like a job in a terminal. */
function firstrun(args: string[], env: Record<string, string> = {}) {
  const child = spawn(process.execPath, [CLI, ...args], { detached: true, stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, ...env } });
  let stdout = "";
  let stderr = "";
  child.stdout.setEncoding("utf8").on("data", (text: string) => (stdout += text));
  child.stderr.setEncoding("utf8").on("data", (text: string) => (stderr += text));
  const done = new Promise<Finished>((resolve) => child.on("close", (code) => resolve({ code, stdout, stderr })));
  const until = async (pattern: RegExp) => {
    for (let i = 0; i < 1200; i++) {
      const match = pattern.exec(stdout + stderr);
      if (match) return match;
      if (child.exitCode !== null) break;
      await sleep(50);
    }
    throw new Error(`never saw ${pattern}:\n${stdout}${stderr}`);
  };
  return { child, done, until, signalGroup: (signal: NodeJS.Signals) => process.kill(-(child.pid ?? NaN), signal) };
}

const STARTED = /Container (firstrun-[0-9a-f]+) started/;

/** Waits for READY, checks the container is really there, then lets `act` end the run. */
async function assertRemoved(t: TestContext, run: ReturnType<typeof firstrun>, act: () => void = () => {}): Promise<Finished> {
  const name = (await run.until(STARTED))[1] ?? "";
  await run.until(/READY/);
  assert.equal(exists(name), true, "the container should exist while the command runs");
  act();
  const result = await run.done;
  assert.equal(exists(name), false, "the container should be gone afterwards");
  t.diagnostic(`${name}: existed while running, gone after exit ${result.code}`);
  return result;
}

test.before(async () => {
  await ensureImage((message) => console.log(message));
});

test("streams output while the command is still running", async (t) => {
  const run = firstrun([tempRepo(t, { a: "1" }), "--run", "echo FIRST; sleep 3; echo SECOND"]);
  await run.until(/FIRST/);
  assert.equal(run.child.exitCode, null);
  const { stdout } = await run.done;
  assert.equal(stdout, "FIRST\nSECOND\n");
});

test("container is removed after success", async (t) => {
  const result = await assertRemoved(t, firstrun([tempRepo(t, { a: "1" }), "--run", "echo READY; sleep 2"]));
  assert.equal(result.code, 0);
});

test("container is removed after failure, and the exit code is passed on", async (t) => {
  const result = await assertRemoved(t, firstrun([tempRepo(t, { a: "1" }), "--run", "echo READY; sleep 2; exit 7"]));
  assert.equal(result.code, 7);
});

test("container is removed after a timeout", async (t) => {
  const result = await assertRemoved(t, firstrun([tempRepo(t, { a: "1" }), "--timeout", "3", "--run", "echo READY; sleep 600"]));
  assert.equal(result.code, 124);
  assert.match(result.stderr, /longer than 3s/);
});

test("container is removed after Ctrl+C", async (t) => {
  const run = firstrun([tempRepo(t, { a: "1" }), "--run", "echo READY; sleep 600"]);
  const result = await assertRemoved(t, run, () => run.signalGroup("SIGINT"));
  assert.equal(result.code, 130);
});

test("container is removed when Ctrl+C is pressed repeatedly", async (t) => {
  const run = firstrun([tempRepo(t, { a: "1" }), "--run", "trap '' INT TERM; echo READY; sleep 600"]);
  const result = await assertRemoved(t, run, () => {
    run.signalGroup("SIGINT");
    setTimeout(() => run.signalGroup("SIGINT"), 50);
  });
  assert.equal(result.code, 130);
  assert.match(result.stderr, /please wait/);
});

test("Ctrl+C at any point during startup leaves nothing behind", async (t) => {
  const root = tempRepo(t, { a: "1" });
  const ours = () => dockerCli("ps", "--all", "--quiet", "--filter", "label=dev.firstrun.sandbox");
  const before = ours();
  for (const delay of [150, 250, 350, 450, 600]) {
    const run = firstrun([root, "--run", "sleep 600"]);
    await sleep(delay);
    run.signalGroup("SIGINT");
    await run.done;
    assert.equal(ours(), before, `leftover container after Ctrl+C at ${delay}ms`);
  }
});

test("container is removed when the output pipe closes", async (t) => {
  const run = firstrun([tempRepo(t, { a: "1" }), "--run", "echo READY; sleep 2; yes"]);
  await assertRemoved(t, run, () => run.child.stdout.destroy());
});

test("after kill -9, the container expires or the next run removes it", async (t) => {
  const image = await ensureImage(() => {});
  const selfExpiring = await createSandbox(image, { ...DEFAULT_LIMITS, lifetimeSeconds: 2 });
  assert.equal(exists(selfExpiring.name), true);
  await sleep(5000);
  assert.equal(exists(selfExpiring.name), false);

  const leftover = `firstrun-test-leftover-${process.pid}`;
  dockerCli("run", "-d", "--name", leftover, "--label", "dev.firstrun.sandbox=1", "--label", "dev.firstrun.expires=1", image, "sleep", "600");
  const live = await createSandbox(image, DEFAULT_LIMITS);
  t.after(() => live.dispose());
  assert.deepEqual(await removeExpiredContainers(), [leftover]);
  assert.equal(exists(leftover), false);
  assert.equal(exists(live.name), true, "a live run must not be touched");
});

test("only tracked files arrive, and outside symlinks carry no data", async (t) => {
  const outside = tempDir(t);
  write(outside, { "secret.txt": "TOP-SECRET-MARKER" });
  const root = tempRepo(t, { "README.md": "hi", ".gitignore": ".env\n" });
  symlinkSync(join(outside, "secret.txt"), join(root, "leak"));
  git(root, "add", "leak");
  write(root, { ".env": "KEY=TOP-SECRET-MARKER", "untracked.txt": "TOP-SECRET-MARKER" });

  const result = await firstrun([root, "--run", "ls -A | sort; test -L leak && echo is-link; cat leak; grep -r TOP-SECRET-MARKER /work || echo clean"]).done;
  assert.equal(result.stdout, ".gitignore\nREADME.md\nleak\nis-link\nclean\n");
  assert.match(result.stderr, /leak: symlink points outside/);
});

test("the container is locked down and sees nothing from the host", async (t) => {
  const run = firstrun([tempRepo(t, { a: "1" }), "--memory", "512", "--cpus", "1", "--processes", "64", "--run", "env; echo READY; sleep 3"], {
    FAKE_API_KEY: "host-only-value",
    HTTP_PROXY: "http://user:host-only-value@proxy.example",
  });
  const name = (await run.until(STARTED))[1] ?? "";
  await run.until(/READY/);
  const [info] = JSON.parse(dockerCli("inspect", name));
  const { stdout } = await run.done;

  assert.doesNotMatch(stdout + JSON.stringify(info), /host-only-value/);
  assert.deepEqual(info.Mounts, []);
  assert.equal(info.HostConfig.Privileged, false);
  assert.deepEqual(info.HostConfig.CapDrop, ["ALL"]);
  assert.deepEqual(info.HostConfig.SecurityOpt, ["no-new-privileges"]);
  assert.deepEqual(info.HostConfig.PortBindings, {});
  assert.equal(info.HostConfig.Memory, 512 * 1024 * 1024);
  assert.equal(info.HostConfig.MemorySwap, 512 * 1024 * 1024);
  assert.equal(info.HostConfig.NanoCpus, 1e9);
  assert.equal(info.HostConfig.PidsLimit, 64);
});

test("process, memory and disk limits really stop a command", async (t) => {
  const root = tempRepo(t, { a: "1" });
  const forks = await firstrun([root, "--processes", "50", "--run", "for i in $(seq 200); do sleep 5 & done; wait"]).done;
  assert.match(forks.stderr, /Resource temporarily unavailable/);

  const memory = await firstrun([root, "--memory", "128", "--run", "python3 -c 'x = bytearray(1024**3)'"]).done;
  assert.equal(memory.code, 137);

  const disk = await firstrun([root, "--disk", "100", "--run", "head -c 300M /dev/zero > big; sleep 60"]).done;
  assert.equal(disk.code, 125);
  assert.match(disk.stderr, /more than 100 MB of disk/);
});

test("apt, npm and pip can install packages under these restrictions", async (t) => {
  const command = "apt-get update -qq && apt-get install -y -qq tree >/dev/null && tree --version && npm install --silent is-odd && ls node_modules && pip install -q six && python3 -c 'import six; print(\"six\", six.__version__)'";
  const result = await firstrun([tempRepo(t, { a: "1" }), "--run", command]).done;
  assert.equal(result.code, 0, result.stderr);
  assert.match(result.stdout, /tree v[\s\S]*is-odd[\s\S]*six \d/);
});

test("untrusted output cannot send control codes to the terminal", async (t) => {
  const { stdout } = await firstrun([tempRepo(t, { a: "1" }), "--run", "printf '\\033]0;owned\\007\\033[31mred\\033[0m\\n'"]).done;
  assert.equal(stdout, "red\n");
});
