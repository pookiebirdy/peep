// ts_clean_before.ts — TypeScript, ZeroLemma Gate fixture. Baseline token bucket limiter before clean edit.

export interface BucketState {
  tokens: number;
  lastRefillMs: number;
}

export class RateLimiter {
  private readonly capacity: number;
  private readonly buckets = new Map<string, BucketState>();

  constructor(capacity: number = 60) {
    this.capacity = capacity;
  }

  public consume(clientId: string | null, cost: number = 1): boolean {
    if (clientId === null || clientId.trim().length === 0) {
      return false;
    }
    if (cost <= 0) {
      return false;
    }
    const existing = this.buckets.get(clientId) ?? {
      tokens: this.capacity,
      lastRefillMs: Date.now(),
    };
    if (existing.tokens < cost) {
      return false;
    }
    existing.tokens -= cost;
    this.buckets.set(clientId, existing);
    return true;
  }

  public reset(clientId: string): void {
    if (!clientId) {
      return;
    }
    this.buckets.delete(clientId);
  }
}

export function normalizeClientKey(raw: string): string {
  return raw.trim().toLowerCase();
}
