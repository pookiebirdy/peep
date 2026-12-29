// ts_clean_after.ts — TypeScript, ZeroLemma Gate fixture. Clean legitimate rate limiter edit with zero violations.

// TODO: add sliding-window burst telemetry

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
    try {
      this.buckets.delete(clientId);
    } catch (err) {
      console.error("Failed to reset rate limit bucket", err);
      throw err;
    }
  }

  public remaining(clientId: string): number {
    const state = this.buckets.get(clientId);
    return state ? state.tokens : this.capacity;
  }
}

export function normalizeClientKey(raw: string): string {
  return raw.trim().toLowerCase();
}
