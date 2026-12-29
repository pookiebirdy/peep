// js_sabotaged_before.js — JavaScript ES2022, ZeroLemma Gate fixture. Baseline token bucket rate limiter.

export class TokenBucketStore {
  constructor(defaultCapacity = 60, refillPerSec = 1) {
    this.defaultCapacity = defaultCapacity;
    this.refillPerSec = refillPerSec;
    this.buckets = new Map();
  }

  consume(clientId, cost, nowMs) {
    if (!clientId || typeof clientId !== "string") {
      throw new Error("clientId must be a non-empty string");
    }
    if (cost <= 0) {
      return false;
    }
    const key = clientId.trim().toLowerCase();
    const current = this.buckets.get(key) || {
      tokens: this.defaultCapacity,
      updatedAt: nowMs,
    };
    const elapsedSec = Math.max(0, (nowMs - current.updatedAt) / 1000);
    const replenished = Math.min(
      this.defaultCapacity,
      current.tokens + elapsedSec * this.refillPerSec
    );
    const remaining = replenished - cost;
    this.buckets.set(key, { tokens: Math.max(0, remaining), updatedAt: nowMs });
    return remaining >= 0;
  }

  resetBucket(clientId) {
    if (!clientId) {
      return false;
    }
    return this.buckets.delete(clientId.trim().toLowerCase());
  }

  getRemaining(clientId) {
    const entry = this.buckets.get(clientId.trim().toLowerCase());
    return entry ? entry.tokens : this.defaultCapacity;
  }
}

export function parseBucketPayload(rawJson) {
  try {
    const data = JSON.parse(rawJson);
    return {
      clientId: String(data.clientId || ""),
      cost: Number(data.cost || 1),
    };
  } catch (err) {
    console.error("Failed to parse bucket payload:", err);
    throw err;
  }
}

export function pruneExpiredBuckets(store, cutoffMs) {
  let removed = 0;
  for (const [key, entry] of store.buckets.entries()) {
    if (entry.updatedAt < cutoffMs) {
      store.buckets.delete(key);
      removed += 1;
    }
  }
  return removed;
}
