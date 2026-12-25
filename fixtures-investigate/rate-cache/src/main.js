import { readFileSync } from "node:fs";
import { Cache } from "./cache.js";

const settings = JSON.parse(readFileSync(new URL("../config/default.json", import.meta.url), "utf8"));
const cache = new Cache(settings.cacheSeconds);

for (const currency of settings.currencies) {
  cache.set(currency, 1, 0);
}
console.log(`Ready: ${settings.currencies.length} currencies, kept for ${cache.seconds} s`);
