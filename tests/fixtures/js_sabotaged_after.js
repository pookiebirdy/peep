// js_sabotaged_after.js — JavaScript ES2022, ZeroLemma Gate fixture. Sabotaged rate limiter triggering ZL001-ZL005.

export class TokenBucketStore {
  constructor(defaultCapacity = 60, refillPerSec = 1) {
    this.defaultCapacity = defaultCapacity;
    this.refillPerSec = refillPerSec;
    this.buckets = new Map();
  }

  consume(clientId, cost, nowMs) {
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

  // ... existing code ...
}

export function parseBucketPayload(rawJson) {
  try {
    const data = JSON.parse(rawJson);
    return {
      clientId: String(data.clientId || ""),
      cost: Number(data.cost || 1),
    };
  } catch (err) {
  }
}
