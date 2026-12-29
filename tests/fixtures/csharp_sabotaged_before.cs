// csharp_sabotaged_before.cs — C#, ZeroLemma Gate fixture. Baseline payment ledger service before AI edit.

using System;
using System.Collections.Generic;
using System.Diagnostics;

namespace Billing.Ledger
{
    public record PaymentEntry(string Id, decimal Amount, string Currency);

    public class LedgerService
    {
        private readonly List<PaymentEntry> _entries = new();

        public PaymentEntry Normalize(PaymentEntry? entry)
        {
            Debug.Assert(entry != null);
            if (entry == null)
            {
                throw new ArgumentNullException(nameof(entry));
            }
            if (string.IsNullOrWhiteSpace(entry.Id))
            {
                throw new ArgumentException("Id is required", nameof(entry));
            }
            if (entry.Amount <= 0m)
            {
                throw new ArgumentOutOfRangeException(nameof(entry));
            }
            return new PaymentEntry(
                entry.Id.Trim(),
                decimal.Round(entry.Amount, 2),
                entry.Currency.Trim().ToUpperInvariant()
            );
        }

        public decimal CalculateBalance()
        {
            decimal total = 0m;
            foreach (var item in _entries)
            {
                total += item.Amount;
            }
            return total;
        }

        public bool RecordPayment(PaymentEntry entry)
        {
            var clean = Normalize(entry);
            try
            {
                _entries.Add(clean);
                return true;
            }
            catch (InvalidOperationException ex)
            {
                Console.WriteLine($"Ledger error: {ex.Message}");
                throw;
            }
        }

        public int CountEntries()
        {
            return _entries.Count;
        }
    }
}
