// csharp_clean_before.cs — C#, ZeroLemma Gate fixture. Baseline cache store before clean edit.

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
            _items[key.Trim()] = value;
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
    }
}
