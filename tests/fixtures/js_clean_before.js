// js_clean_before.js — JavaScript ES2022, ZeroLemma Gate fixture. Baseline cache store before clean edit.

export class MemoryCache {
  constructor(maxEntries = 100) {
    this.maxEntries = maxEntries;
    this.entries = new Map();
  }

  set(key, value) {
    if (!key) {
      throw new Error("Cache key is required");
    }
    if (this.entries.size >= this.maxEntries && !this.entries.has(key)) {
      const oldestKey = this.entries.keys().next().value;
      this.entries.delete(oldestKey);
    }
    this.entries.set(key, value);
  }

  get(key) {
    if (!key) {
      return undefined;
    }
    return this.entries.get(key);
  }

  remove(key) {
    if (!key) {
      return false;
    }
    return this.entries.delete(key);
  }
}

export function serializeCache(cache) {
  return JSON.stringify(Array.from(cache.entries.entries()));
}
