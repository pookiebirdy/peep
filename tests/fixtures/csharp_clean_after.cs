// csharp_clean_after.cs — C#, ZeroLemma Gate fixture. Clean legitimate cache store edit with zero violations.

// TODO: add sliding expiration timestamps

using System;
using System.Collections.Generic;
using System.Diagnostics;

namespace App.Cache
{
    public class MemoryCacheStore
    {
        private readonly Dictionary<string, string> _items = new();

        public void Set(string? key, string value)
        {
            Debug.Assert(key != null);
            if (string.IsNullOrWhiteSpace(key))
            {
                throw new ArgumentException("key is required", nameof(key));
            }
            try
            {
                _items[key.Trim()] = value;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine($"Cache write failed: {ex.Message}");
                throw;
            }
        }

        public string? Get(string? key)
        {
            if (string.IsNullOrWhiteSpace(key))
            {
                return null;
            }
            return _items.TryGetValue(key.Trim(), out var value) ? value : null;
        }

        public bool Remove(string? key)
        {
            if (string.IsNullOrWhiteSpace(key))
            {
                return false;
            }
            return _items.Remove(key.Trim());
        }

        public int Count()
        {
            return _items.Count;
        }
    }
}
