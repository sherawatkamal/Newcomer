/** The key from the link that `newcomer serve` prints. Never a cookie: browsers send those to every port of a
 * host, so also to other local web servers. Storage belongs to one origin, which includes the port. */
const NAME = "newcomer-key";
let memory = "";

function stored(): string {
  try {
    return localStorage.getItem(NAME) ?? memory;
  } catch {
    return memory; // storage is switched off
  }
}

function store(key: string) {
  memory = key;
  try {
    localStorage.setItem(NAME, key);
  } catch { /* then it lasts as long as this page */ }
}

/** Every request to the server goes through here. Nothing is ever sent to another address. */
export function send(path: `/api/${string}`, options: RequestInit = {}, key = stored()): Promise<Response> {
  const headers = new Headers(options.headers);
  headers.set("Authorization", `Bearer ${key}`);
  return fetch(path, { ...options, headers, credentials: "omit", redirect: "error" });
}

/** Takes the key out of the address. Says whether there was one that works. */
export async function takeKey(): Promise<boolean> {
  const key = new URLSearchParams(location.hash.slice(1)).get("key");
  if (!key) return false;
  history.replaceState(null, "", location.pathname + location.search);
  // Any website can link here with a wrong key. That must not replace one that works.
  const works = await send("/api/investigations", {}, key).then((answer) => answer.ok, () => false);
  if (works) store(key);
  return works;
}
