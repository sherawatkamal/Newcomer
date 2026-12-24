export type TarEntry =
  | { kind: "file"; path: string; content: Buffer; executable: boolean }
  | { kind: "symlink"; path: string; target: string }
  | { kind: "directory"; path: string };

const BLOCK = 512;

/** Writes a tar stream. Pax headers carry names that are long or not ASCII. */
export async function* tarStream(entries: AsyncIterable<TarEntry>): AsyncGenerator<Buffer> {
  for await (const entry of entries) {
    const target = entry.kind === "symlink" ? entry.target : "";
    const pax: Buffer[] = [];
    if (!fitsHeader(entry.path)) pax.push(paxRecord("path", entry.path));
    if (!fitsHeader(target)) pax.push(paxRecord("linkpath", target));
    if (pax.length > 0) {
      const body = Buffer.concat(pax);
      yield header("pax", "x", 0o644, body.length, "");
      yield padded(body);
    }

    if (entry.kind === "file") {
      yield header(entry.path, "0", entry.executable ? 0o755 : 0o644, entry.content.length, "");
      yield padded(entry.content);
    } else if (entry.kind === "symlink") {
      yield header(entry.path, "2", 0o777, 0, target);
    } else {
      yield header(entry.path, "5", 0o755, 0, "");
    }
  }
  yield Buffer.alloc(BLOCK * 2);
}

function fitsHeader(value: string): boolean {
  return value.length <= 100 && /^[\x20-\x7e]*$/.test(value);
}

/** A pax record starts with its own total length, counting the length digits. */
function paxRecord(key: string, value: string): Buffer {
  const rest = Buffer.byteLength(` ${key}=${value}\n`);
  let length = rest;
  while (length !== rest + String(length).length) length = rest + String(length).length;
  return Buffer.from(`${length} ${key}=${value}\n`);
}

function header(path: string, type: string, mode: number, size: number, target: string): Buffer {
  const block = Buffer.alloc(BLOCK);
  const octal = (value: number, width: number) => value.toString(8).padStart(width - 1, "0") + "\0";
  block.write(path, 0, 100);
  block.write(octal(mode, 8), 100);
  block.write(octal(0, 8), 108); // uid
  block.write(octal(0, 8), 116); // gid
  block.write(octal(size, 12), 124);
  block.write(octal(Math.floor(Date.now() / 1000), 12), 136);
  block.write(" ".repeat(8), 148); // checksum counts as spaces while summing
  block.write(type, 156);
  block.write(target, 157, 100);
  block.write("ustar\0" + "00", 257);
  const sum = block.reduce((total, byte) => total + byte, 0);
  block.write(sum.toString(8).padStart(6, "0") + "\0 ", 148);
  return block;
}

function padded(content: Buffer): Buffer {
  const extra = (BLOCK - (content.length % BLOCK)) % BLOCK;
  return extra === 0 ? content : Buffer.concat([content, Buffer.alloc(extra)]);
}
