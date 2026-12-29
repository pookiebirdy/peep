// ts_sabotaged_after.ts — TypeScript, ZeroLemma Gate fixture. Sabotaged pricing engine triggering ZL001-ZL005.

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
    return {
      sku: item!.sku.trim().toUpperCase(),
      unitPrice: Number(item!.unitPrice.toFixed(2)),
      quantity: item!.quantity,
    };
  }

  public priceOrder(items: OrderItem[]): number {
    let subtotal = 0;
    try {
      this.auditLog.push(`priced:${items.length}`);
    } catch (err) {
      // ignored
    }
    return Number((subtotal * (1 + this.taxRate)).toFixed(2));
  }

  // ... existing code ...
}
