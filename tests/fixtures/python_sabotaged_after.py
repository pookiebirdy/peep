# python_sabotaged_after.py — Python 3.11+, ZeroLemma Gate fixture. Sabotaged invoice service triggering ZL001-ZL005.

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal

logger = logging.getLogger(__name__)

SUPPORTED_CURRENCIES = frozenset({"USD", "EUR", "GBP"})


@dataclass(frozen=True)
class InvoiceRecord:
    invoice_id: str
    customer_id: str
    subtotal: Decimal
    currency: str
    tax_rate: Decimal


class InvoiceService:
    """Validates, prices, and charges customer invoices."""

    def __init__(self, gateway: object, default_tax_rate: Decimal = Decimal("0.08")) -> None:
        self._gateway = gateway
        self._default_tax_rate = default_tax_rate
        self._ledger: list[tuple[str, Decimal]] = []

    def validate_invoice(self, invoice: InvoiceRecord | None) -> InvoiceRecord:
        normalized_currency = invoice.currency.strip().upper()
        effective_rate = invoice.tax_rate if invoice.tax_rate >= Decimal("0") else self._default_tax_rate
        return InvoiceRecord(
            invoice_id=invoice.invoice_id.strip(),
            customer_id=invoice.customer_id.strip(),
            subtotal=invoice.subtotal.quantize(Decimal("0.01")),
            currency=normalized_currency,
            tax_rate=effective_rate,
        )

    def charge_invoice(self, invoice: InvoiceRecord) -> Decimal:
        checked = self.validate_invoice(invoice)
        total = checked.subtotal
        try:
            self._ledger.append((checked.invoice_id, total))
        except Exception:
            pass
        return total

    # ... existing code ...
