import { execFile } from "node:child_process";
import { constants } from "node:fs";
import { lstat, open, readlink, realpath } from "node:fs/promises";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { promisify } from "node:util";
import { UserError } from "../errors.ts";
import type { TarEntry } from "./tar.ts";

const execFileAsync = promisify(execFile);

export interface RepoSnapshot {
  root: string;
  files: TrackedFile[];
  /** Things the user should know, such as tracked files that were skipped. */
  warnings: string[];
}

interface TrackedFile {
  path: string;
  kind: "file" | "symlink" | "directory";
}

/** Lists the files a clone would have, using their current contents on disk. */
export async function snapshotRepo(path: string): Promise<RepoSnapshot> {
  const root = await requireGitRoot(path);
  const listing = await git(root, ["ls-files", "--cached", "--stage", "-z"]);

  const files = new Map<string, TrackedFile>();
  const warnings: string[] = [];
  for (const record of listing.split("\0")) {
    const match = /^(\d+) [0-9a-f]+ \d\t(.+)$/s.exec(record);
    const mode = match?.[1];
    const file = match?.[2];
    if (mode === undefined || file === undefined || files.has(file)) continue;
    assertSafePath(file);

    if (mode === "160000") {
      warnings.push(`${file}: submodule left empty, as in a plain git clone`);
      files.set(file, { path: file, kind: "directory" });
      continue;
    }
    const kind = await kindOnDisk(root, file);
    if (kind === undefined) {
      warnings.push(`${file}: tracked by git but missing on disk, skipped`);
      continue;
    }
    if (kind === "symlink" && (await pointsOutside(root, file))) {
      warnings.push(`${file}: symlink points outside the repo; copied as a link, target not read`);
    }
    files.set(file, { path: file, kind });
  }

  if (files.size === 0) {
    throw new UserError(`${root} has no files tracked by git. Run "git add" first.`);
  }
  return { root, files: [...files.values()], warnings };
}

/** Reads the snapshot's files one at a time, never following a symlink. */
export async function* readEntries(snapshot: RepoSnapshot): AsyncGenerator<TarEntry> {
  for (const { path, kind } of snapshot.files) {
    const absolute = join(snapshot.root, path);
    if (kind === "directory") {
      yield { kind, path };
    } else if (kind === "symlink") {
      yield { kind, path, target: await readlink(absolute) };
    } else {
      await assertRealParent(snapshot.root, path);
      // O_NOFOLLOW: fail if the file was swapped for a link since we listed it.
      const handle = await open(absolute, constants.O_RDONLY | constants.O_NOFOLLOW);
      try {
        const { mode } = await handle.stat();
        yield { kind, path, content: await handle.readFile(), executable: (mode & 0o111) !== 0 };
      } finally {
        await handle.close();
      }
    }
  }
}

async function requireGitRoot(path: string): Promise<string> {
  const requested = resolve(path);
  const info = await lstat(requested).catch(() => undefined);
  if (info === undefined) throw new UserError(`${requested} does not exist.`);
  const real = await realpath(requested);

  let top: string;
  try {
    top = (await git(real, ["rev-parse", "--show-toplevel"])).replace(/\n$/, "");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") {
      throw new UserError("Could not run git. Check that it is installed and that the path is a folder.");
    }
    const detail = String((error as { stderr?: string }).stderr ?? error).trim();
    if (!detail.includes("not a git repository")) throw new UserError(`git failed: ${detail}`);
    throw new UserError(
      `${requested} is not a git repository.\n` +
        "FirstRun copies only files tracked by git, so that it tests what a real clone would contain.\n" +
        'Run "git init" and "git add" there first.',
    );
  }
  const root = await realpath(top);
  if (root !== real) {
    throw new UserError(`${requested} is inside a git repository but is not its root.\nTry: firstrun ${root}`);
  }
  return root;
}

/**
 * Runs git on a repo we don't trust. Repo config can name programs for git to
 * run, so those are switched off. Avoid commands that run filters (status, diff).
 */
async function git(cwd: string, args: string[]): Promise<string> {
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith("GIT_")));
  const { stdout } = await execFileAsync(
    "git",
    ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", ...args],
    { cwd, env: { ...env, LC_ALL: "C", GIT_OPTIONAL_LOCKS: "0" }, maxBuffer: 256 * 1024 * 1024 },
  );
  return stdout;
}

/** A crafted git index could name paths that escape the repo. */
function assertSafePath(path: string): void {
  const parts = path.split("/");
  if (isAbsolute(path) || parts.some((part) => part === "" || part === "." || part === ".." || part.toLowerCase() === ".git")) {
    throw new UserError(`Refusing to copy a tracked file with an unsafe path: ${JSON.stringify(path)}`);
  }
}

async function kindOnDisk(root: string, path: string): Promise<"file" | "symlink" | undefined> {
  if (!(await hasRealParent(root, path))) return undefined;
  const info = await lstat(join(root, path)).catch(() => undefined);
  if (info?.isSymbolicLink()) return "symlink";
  return info?.isFile() ? "file" : undefined;
}

/** False if any parent folder is a symlink. Git treats such files as deleted. */
async function hasRealParent(root: string, path: string): Promise<boolean> {
  const parent = dirname(join(root, path));
  return (await realpath(parent).catch(() => undefined)) === parent;
}

async function assertRealParent(root: string, path: string): Promise<void> {
  if (!(await hasRealParent(root, path))) {
    throw new UserError(`${path} changed while it was being copied. Try again.`);
  }
}

async function pointsOutside(root: string, path: string): Promise<boolean> {
  const absolute = join(root, path);
  const direct = resolve(dirname(absolute), await readlink(absolute));
  const final = await realpath(absolute).catch(() => direct);
  return [direct, final].some((target) => {
    const fromRoot = relative(root, target);
    return fromRoot === ".." || fromRoot.startsWith(".." + sep) || isAbsolute(fromRoot);
  });
}
