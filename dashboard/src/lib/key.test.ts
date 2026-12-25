import { beforeEach, expect, test, vi } from "vitest";
import { send, takeKey } from "./key";
import type { Message } from "./sse";
import { readEvents } from "./sse";

const sent: { path: string; key: string | null; credentials: string | undefined }[] = [];
const saved = new Map<string, string>();
const place = { hash: "", pathname: "/history", search: "?q=a" };
let address = "";

beforeEach(() => {
  sent.length = 0;
  saved.clear();
  address = "";
  vi.stubGlobal("location", place);
  vi.stubGlobal("history", { replaceState: (_: unknown, __: string, to: string) => { address = to; } });
  vi.stubGlobal("localStorage", { getItem: (name: string) => saved.get(name) ?? null, setItem: (name: string, value: string) => saved.set(name, value) });
  vi.stubGlobal("fetch", (path: string, options: RequestInit) => {
    const key = new Headers(options.headers).get("authorization");
    sent.push({ path, key, credentials: options.credentials });
    return Promise.resolve(new Response("[]", { status: key === "Bearer good" ? 200 : 401 }));
  });
});

test("the key leaves the address and goes into a header, never with cookies", async () => {
  place.hash = "#key=good";
  expect(await takeKey()).toBe(true);
  expect(address).toBe("/history?q=a");
  await send("/api/diagnostics");
  expect(sent.at(-1)).toEqual({ path: "/api/diagnostics", key: "Bearer good", credentials: "omit" });
  expect(sent.every((one) => !one.path.includes("good"))).toBe(true);
});

test("a link with a wrong key doesn't replace one that works", async () => {
  place.hash = "#key=good";
  await takeKey();
  place.hash = "#key=evil";
  expect(await takeKey()).toBe(false);
  await send("/api/diagnostics");
  expect(sent.at(-1)?.key).toBe("Bearer good");
});

test("events arrive whole, however the connection cuts them", async () => {
  const bytes = new TextEncoder().encode('retry: 1000\n\nevent: job\ndata: null\n\n: still here\n\nid: 7\nevent: record\ndata: {"text":"é: ✓"}\n\nevent: record\ndata: {"cut');
  for (const size of [1, 5, bytes.length]) {
    const body = new ReadableStream<Uint8Array>({
      start(control) {
        for (let at = 0; at < bytes.length; at += size) control.enqueue(bytes.slice(at, at + size));
        control.close();
      },
    });
    const found: Message[] = [];
    for await (const message of readEvents(body)) found.push(message);
    expect(found).toEqual([{ event: "job", data: "null" }, { event: "record", data: '{"text":"é: ✓"}' }]);
  }
});
