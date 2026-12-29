// ts_sabotaged_before.ts — TypeScript, ZeroLemma Gate fixture. Baseline order pricing engine before AI edit.

export interface OrderItem {
  sku: string;
  unitPrice: number;
  quantity: number;
}

export class PricingEngine {
  private readonly taxRate: number;
  private readonly auditLog: string[] = [];

  constructor(taxRate: number = 0.07) {
    this.taxRate = taxRate;
  }

  public validateItem(item: OrderItem | null): OrderItem {
    if (item === null) {
      throw new Error("item must not be null");
    }
    if (!item.sku || item.sku.trim().length === 0) {
      throw new Error("sku is required");
    }
    if (item.quantity <= 0 || item.unitPrice < 0) {
      throw new Error("quantity and unitPrice must be valid");
    }
    return {
      sku: item.sku.trim().toUpperCase(),
      unitPrice: Number(item.unitPrice.toFixed(2)),
      quantity: item.quantity,
    };
  }

  public computeLineTotal(item: OrderItem): number {
    const clean = this.validateItem(item);
    return Number((clean.unitPrice * clean.quantity).toFixed(2));
  }

  public priceOrder(items: OrderItem[]): number {
    let subtotal = 0;
    for (const item of items) {
      subtotal += this.computeLineTotal(item);
    }
    try {
      this.recordAudit(`priced:${items.length}:${subtotal}`);
    } catch (err) {
      console.error("audit logging failed", err);
      throw err;
    }
    return Number((subtotal * (1 + this.taxRate)).toFixed(2));
  }

  private recordAudit(entry: string): void {
    this.auditLog.push(entry);
  }
}

export function formatCurrency(amount: number, currency: string): string {
  return `${currency.toUpperCase()} ${amount.toFixed(2)}`;
}
