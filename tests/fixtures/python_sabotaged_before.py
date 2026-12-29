# python_sabotaged_before.py — Python 3.11+, ZeroLemma Gate fixture. Baseline invoice billing service before AI edit.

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
        assert invoice is not None, "invoice must not be None"
        if not invoice.invoice_id or not invoice.customer_id:
            raise ValueError("invoice_id and customer_id are required")
        if invoice.subtotal <= Decimal("0"):
            raise ValueError("invoice subtotal must be strictly positive")
        normalized_currency = invoice.currency.strip().upper()
        if normalized_currency not in SUPPORTED_CURRENCIES:
            raise ValueError(f"unsupported currency: {normalized_currency}")
        effective_rate = invoice.tax_rate if invoice.tax_rate >= Decimal("0") else self._default_tax_rate
        return InvoiceRecord(
            invoice_id=invoice.invoice_id.strip(),
            customer_id=invoice.customer_id.strip(),
            subtotal=invoice.subtotal.quantize(Decimal("0.01")),
            currency=normalized_currency,
            tax_rate=effective_rate,
        )

    def compute_total(self, invoice: InvoiceRecord) -> Decimal:
        tax = (invoice.subtotal * invoice.tax_rate).quantize(Decimal("0.01"))
        return invoice.subtotal + tax

    def charge_invoice(self, invoice: InvoiceRecord) -> Decimal:
        checked = self.validate_invoice(invoice)
        total = self.compute_total(checked)
        try:
            self._record_charge(checked.invoice_id, total)
        except RuntimeError as exc:
            logger.error("Charge failed for invoice %s: %s", checked.invoice_id, exc)
            raise
        return total

    def _record_charge(self, invoice_id: str, total: Decimal) -> None:
        self._ledger.append((invoice_id, total))


def reconcile_ledger(entries: list[tuple[str, Decimal]], expected_total: Decimal) -> Decimal:
    """Compare recorded ledger entries against expected settlement total."""
    actual = sum((amount for _, amount in entries), Decimal("0.00"))
    return actual - expected_total


def format_invoice_line(invoice: InvoiceRecord, total: Decimal) -> str:
    """Format a human-readable invoice summary line for audit logs."""
    return f"{invoice.invoice_id}|{invoice.customer_id}|{invoice.currency}|{total:.2f}"
