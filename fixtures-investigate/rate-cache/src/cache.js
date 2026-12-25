export class Cache {
  constructor(seconds) {
    if (!(seconds > 0)) {
      throw new RangeError(`cacheSeconds must be a positive number, got ${seconds}`);
    }
    this.seconds = seconds;
    this.entries = new Map();
  }

  set(key, value, now) {
    this.entries.set(key, { value, until: now + this.seconds });
  }

  get(key, now) {
    const entry = this.entries.get(key);
    return entry && entry.until > now ? entry.value : undefined;
  }
}
