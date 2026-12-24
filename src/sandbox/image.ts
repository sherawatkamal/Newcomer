import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { docker, dockerOk } from "./docker-cli.ts";

const DOCKERFILE = new URL("../../docker/Dockerfile", import.meta.url);

/** Returns the sandbox image's tag, building it if this version doesn't exist yet. */
export async function ensureImage(log: (message: string) => void, signal?: AbortSignal): Promise<string> {
  const dockerfile = await readFile(DOCKERFILE);
  const tag = `firstrun-sandbox:${createHash("sha256").update(dockerfile).digest("hex").slice(0, 12)}`;

  await dockerOk(["version", "--format", "{{.Server.Version}}"], { signal, timeoutMs: 30_000 });
  if ((await docker(["image", "inspect", tag], { signal })).exitCode === 0) return tag;

  log("Building the sandbox image. This happens once and can take a few minutes.");
  // "-" sends only the Dockerfile, so no host files can end up in the image.
  await dockerOk(["build", "--tag", tag, "-"], {
    signal,
    input: (async function* () {
      yield dockerfile;
    })(),
  });
  return tag;
}
