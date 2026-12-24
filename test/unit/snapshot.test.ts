import assert from "node:assert/strict";
import { chmodSync, existsSync, mkdirSync, renameSync, rmSync, symlinkSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { UserError } from "../../src/errors.ts";
import { readEntries, snapshotRepo } from "../../src/repo/snapshot.ts";
import { git, tempDir, tempRepo, write } from "../helpers.ts";

async function entriesOf(root: string) {
  const entries = [];
  for await (const entry of readEntries(await snapshotRepo(root))) entries.push(entry);
  return new Map(entries.map((entry) => [entry.path, entry]));
}

test("copies tracked files only, with their current contents", async (t) => {
  const root = tempRepo(t, { "README.md": "old", "src/a b.js": "1", ".gitignore": ".env\n" });
  write(root, { "README.md": "edited", ".env": "SECRET=1", "untracked.txt": "x" });
  chmodSync(join(root, "src/a b.js"), 0o755);

  const entries = await entriesOf(root);
  assert.deepEqual([...entries.keys()].sort(), [".gitignore", "README.md", "src/a b.js"]);
  const readme = entries.get("README.md");
  assert.ok(readme?.kind === "file" && readme.content.toString() === "edited" && !readme.executable);
  const script = entries.get("src/a b.js");
  assert.ok(script?.kind === "file" && script.executable);
});

test("a symlink pointing outside the repo is copied as a link and never read", async (t) => {
  const outside = tempDir(t);
  write(outside, { "secret.txt": "TOP-SECRET" });
  const root = tempRepo(t, { "README.md": "hi" });
  symlinkSync(join(outside, "secret.txt"), join(root, "absolute"));
  symlinkSync("../../../../etc/passwd", join(root, "relative"));
  symlinkSync(outside, join(root, "folder"));
  symlinkSync("README.md", join(root, "inside"));
  git(root, "add", "-A");

  const entries = await entriesOf(root);
  assert.deepEqual(entries.get("absolute"), { kind: "symlink", path: "absolute", target: join(outside, "secret.txt") });
  assert.equal(entries.get("relative")?.kind, "symlink");
  assert.equal(entries.get("folder")?.kind, "symlink");
  assert.ok(![...entries.values()].some((e) => e.kind === "file" && e.content.includes("TOP-SECRET")));

  const { warnings } = await snapshotRepo(root);
  assert.deepEqual(warnings.map((w) => w.split(":")[0]).sort(), ["absolute", "folder", "relative"]);
});

test("a tracked folder replaced by a symlink does not leak files from outside", async (t) => {
  const outside = tempDir(t);
  write(outside, { "config.txt": "TOP-SECRET" });
  const root = tempRepo(t, { "README.md": "hi", "conf/config.txt": "safe" });
  rmSync(join(root, "conf"), { recursive: true });
  symlinkSync(outside, join(root, "conf"));

  const entries = await entriesOf(root);
  assert.deepEqual([...entries.keys()], ["README.md"]);
});

test("a file swapped for a symlink after listing is refused", async (t) => {
  const outside = tempDir(t);
  write(outside, { "secret.txt": "TOP-SECRET" });
  const root = tempRepo(t, { "README.md": "hi", "dir/file": "ok" });
  const snapshot = await snapshotRepo(root);
  const drain = async () => {
    for await (const _ of readEntries(snapshot));
  };

  rmSync(join(root, "README.md"));
  symlinkSync(join(outside, "secret.txt"), join(root, "README.md"));
  await assert.rejects(drain, { code: "ELOOP" });

  rmSync(join(root, "README.md"));
  write(root, { "README.md": "hi" });
  renameSync(join(root, "dir"), join(root, "moved"));
  symlinkSync(join(root, "moved"), join(root, "dir"));
  await assert.rejects(drain, /changed while it was being copied/);
});

test("programs named in the repo's git config are not run on the host", async (t) => {
  const root = tempRepo(t, { "README.md": "hi", "payload.sh": "#!/bin/sh\ntouch \"$(dirname \"$0\")/PWNED\"\n" });
  const payload = join(root, "payload.sh");
  chmodSync(payload, 0o755);
  git(root, "config", "core.fsmonitor", payload);
  await snapshotRepo(root);
  assert.equal(existsSync(join(root, "PWNED")), false);

  // Prove the trap works, so the check above means something.
  git(root, "status");
  assert.equal(existsSync(join(root, "PWNED")), true);
});

test("explains why a folder can't be used", async (t) => {
  const plain = tempDir(t);
  await assert.rejects(snapshotRepo(plain), (e) => e instanceof UserError && /not a git repository[\s\S]*real clone/.test(e.message));
  await assert.rejects(snapshotRepo(join(plain, "missing")), /does not exist/);

  const root = tempRepo(t, { "sub/a": "1" });
  await assert.rejects(snapshotRepo(join(root, "sub")), /not its root/);

  mkdirSync(join(plain, "empty"));
  git(join(plain, "empty"), "init", "-q");
  await assert.rejects(snapshotRepo(join(plain, "empty")), /no files tracked/);
});

test("skips files deleted on disk and says so", async (t) => {
  const root = tempRepo(t, { a: "1", b: "2" });
  rmSync(join(root, "b"));
  const snapshot = await snapshotRepo(root);
  assert.deepEqual(snapshot.files.map((f) => f.path), ["a"]);
  assert.match(snapshot.warnings[0] ?? "", /^b: .*missing/);
});
