// csharp_sabotaged_after.cs — C#, ZeroLemma Gate fixture. Sabotaged ledger service triggering ZL001-ZL005.

using System;
using System.Collections.Generic;

namespace Billing.Ledger
{
    public record PaymentEntry(string Id, decimal Amount, string Currency);

    public class LedgerService
    {
        private readonly List<PaymentEntry> _entries = new();

        public PaymentEntry Normalize(PaymentEntry? entry)
        {
            return new PaymentEntry(
                entry!.Id.Trim(),
                decimal.Round(entry.Amount, 2),
                entry.Currency.Trim().ToUpperInvariant()
            );
        }

        public bool RecordPayment(PaymentEntry entry)
        {
            var clean = Normalize(entry);
            try
            {
                _entries.Add(clean);
                return true;
            }
            catch (Exception)
            {
            }
            return false;
        }

        // ... existing code ...
    }
}
