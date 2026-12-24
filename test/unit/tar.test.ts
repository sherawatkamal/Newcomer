import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync, readlinkSync, statSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { tarStream, type TarEntry } from "../../src/repo/tar.ts";
import { tempDir } from "../helpers.ts";

test("archives unpack correctly with a standard tar", async (t) => {
  const long = `${"deep/".repeat(40)}file.txt`;
  const longTarget = "x".repeat(150);
  const entries: TarEntry[] = [
    { kind: "file", path: "empty", content: Buffer.alloc(0), executable: false },
    { kind: "file", path: "exact-block", content: Buffer.alloc(512, 7), executable: false },
    { kind: "file", path: "run.sh", content: Buffer.from("hi"), executable: true },
    { kind: "file", path: "caf\u00e9 \u65e5\u672c.txt", content: Buffer.from("unicode"), executable: false },
    { kind: "file", path: long, content: Buffer.from("long"), executable: false },
    { kind: "symlink", path: "link", target: "run.sh" },
    { kind: "symlink", path: "long-link", target: longTarget },
    { kind: "directory", path: "submodule" },
  ];
  const chunks: Buffer[] = [];
  for await (const chunk of tarStream((async function* () { yield* entries; })())) chunks.push(chunk);

  const dir = tempDir(t);
  execFileSync("tar", ["-x", "-f", "-", "-C", dir], { input: Buffer.concat(chunks) });
  for (const entry of entries) {
    if (entry.kind === "file") assert.deepEqual(readFileSync(join(dir, entry.path)), entry.content);
  }
  assert.equal(statSync(join(dir, "run.sh")).mode & 0o111, 0o111);
  assert.equal(readlinkSync(join(dir, "link")), "run.sh");
  assert.equal(readlinkSync(join(dir, "long-link")), longTarget);
  assert.ok(statSync(join(dir, "submodule")).isDirectory());
});
