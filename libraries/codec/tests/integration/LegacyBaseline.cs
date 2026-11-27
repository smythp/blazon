// Legacy compatibility baseline. Compiled with tools/qud/mod/blazon/BlazonJson.cs
// at its recorded hash by the runner; never with the new library. Feeds each
// vector program to BlazonJson.Serialize through ordered legacy containers and
// records sha256/size or the thrown exception type. compare_legacy.py holds
// these PRESENT LEGACY OBSERVATIONS against the vectors' recorded legacy
// expectations and the retained corpus bytes. This is not primary coverage.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using Blazon;

namespace Blazon.Source.Codec.LegacyBaseline
{
    // Ordered dictionary that preserves insertion order and allows duplicate
    // keys, so the legacy serializer sees exactly the supplied member order.
    sealed class OrderedMap : IDictionary<string, object>
    {
        public readonly List<KeyValuePair<string, object>> Entries = new List<KeyValuePair<string, object>>();
        public object this[string key] { get { throw new NotSupportedException(); } set { throw new NotSupportedException(); } }
        public ICollection<string> Keys { get { throw new NotSupportedException(); } }
        public ICollection<object> Values { get { throw new NotSupportedException(); } }
        public int Count { get { return Entries.Count; } }
        public bool IsReadOnly { get { return false; } }
        public void Add(string key, object value) { Entries.Add(new KeyValuePair<string, object>(key, value)); }
        public void Add(KeyValuePair<string, object> item) { Entries.Add(item); }
        public void Clear() { Entries.Clear(); }
        public bool Contains(KeyValuePair<string, object> item) { throw new NotSupportedException(); }
        public bool ContainsKey(string key) { throw new NotSupportedException(); }
        public void CopyTo(KeyValuePair<string, object>[] array, int arrayIndex) { throw new NotSupportedException(); }
        public bool Remove(string key) { throw new NotSupportedException(); }
        public bool Remove(KeyValuePair<string, object> item) { throw new NotSupportedException(); }
        public bool TryGetValue(string key, out object value) { throw new NotSupportedException(); }
        public IEnumerator<KeyValuePair<string, object>> GetEnumerator() { return Entries.GetEnumerator(); }
        IEnumerator IEnumerable.GetEnumerator() { return Entries.GetEnumerator(); }
    }

    sealed class Member { public string Key; public object Value; public bool NullKey; }

    static class Program
    {
        static int Main(string[] args)
        {
            if (args.Length != 4 || args[0] != "--vectors" || args[2] != "--results") { Console.Error.WriteLine("usage: --vectors FILE --results OUT"); return 2; }
            if (!File.Exists(args[1])) { Console.Error.WriteLine("setup failure: vectors missing"); return 2; }
            int count = 0;
            using (StreamWriter w = new StreamWriter(args[3], false, new UTF8Encoding(false)))
            {
                w.NewLine = "\n";
                w.WriteLine("# mode=legacy-baseline runtime=mono");
                string id = null; List<string> program = new List<string>();
                foreach (string raw in File.ReadLines(args[1]))
                {
                    string line = raw.TrimEnd('\r');
                    if (line.Length == 0) continue;
                    if (id == null) { if (!line.StartsWith("case ", StringComparison.Ordinal)) { Console.Error.WriteLine("setup failure: malformed vectors"); return 2; } id = line.Split(' ')[1]; program.Clear(); }
                    else if (line == "end") { w.WriteLine(id + "\t" + Run(program)); count++; id = null; }
                    else if (line.StartsWith("expect ", StringComparison.Ordinal)) { }
                    else program.Add(line);
                }
            }
            Console.WriteLine("legacy cases=" + count);
            return count > 0 ? 0 : 1;
        }

        static string Units(string hex)
        {
            if (hex == "-") return "";
            char[] cs = new char[hex.Length / 4];
            for (int i = 0; i < cs.Length; i++) cs[i] = (char)Convert.ToInt32(hex.Substring(4 * i, 4), 16);
            return new string(cs);
        }

        static string Runs(string spec)
        {
            StringBuilder sb = new StringBuilder();
            foreach (string piece in spec.Split(',')) { string[] uc = piece.Split(':'); sb.Append((char)Convert.ToInt32(uc[0], 16), int.Parse(uc[1], CultureInfo.InvariantCulture)); }
            return sb.ToString();
        }

        static string Run(List<string> program)
        {
            List<object> stack = new List<object>();
            try
            {
                foreach (string line in program)
                {
                    string[] p = line.Split(' ');
                    switch (p[0])
                    {
                        case "null": stack.Add(null); break;
                        case "bool": stack.Add(p[1] == "true"); break;
                        case "int": stack.Add(long.Parse(p[1], CultureInfo.InvariantCulture)); break;
                        case "uint64": stack.Add(ulong.Parse(p[1], CultureInfo.InvariantCulture)); break;
                        case "text": stack.Add(Units(p[1])); break;
                        case "text-runs": stack.Add(Runs(p[1])); break;
                        case "text-null": stack.Add(null); break;
                        case "member": { object v = Pop(stack); stack.Add(new Member { Key = Units(p[1]), Value = v }); break; }
                        case "member-runs": { object v = Pop(stack); stack.Add(new Member { Key = Runs(p[1]), Value = v }); break; }
                        case "member-nullkey": { object v = Pop(stack); stack.Add(new Member { NullKey = true, Value = v }); break; }
                        case "member-nullvalue": stack.Add(new Member { Key = Units(p[1]), Value = null }); break;
                        case "member-nullvalue-runs": stack.Add(new Member { Key = Runs(p[1]), Value = null }); break;
                        case "member-nullkey-nullvalue": stack.Add(new Member { NullKey = true, Value = null }); break;
                        case "member-index-repeat": { object v = Pop(stack); int n = int.Parse(p[1], CultureInfo.InvariantCulture); for (int i = 0; i < n; i++) stack.Add(new Member { Key = i.ToString(CultureInfo.InvariantCulture), Value = v }); break; }
                        case "dup": stack.Add(stack[stack.Count - 1]); break;
                        case "null-repeat": { int n = int.Parse(p[1], CultureInfo.InvariantCulture); for (int i = 0; i < n; i++) stack.Add(null); break; }
                        case "array": stack.Add(PopList(stack, int.Parse(p[1], CultureInfo.InvariantCulture))); break;
                        case "array-params-null": case "array-literal-null": stack.Add(null); break;
                        case "array-single-null": stack.Add(new List<object> { null }); break;
                        case "array-x-null": { object x = Pop(stack); stack.Add(new List<object> { x, null }); break; }
                        case "array-with-null": { List<object> l = PopList(stack, int.Parse(p[1], CultureInfo.InvariantCulture)); l.Insert(int.Parse(p[2], CultureInfo.InvariantCulture), null); stack.Add(l); break; }
                        case "object": stack.Add(PopMap(stack, int.Parse(p[1], CultureInfo.InvariantCulture))); break;
                        case "object-params-null": case "object-literal-null": stack.Add(null); break;
                        case "object-single-null": case "object-var-null": case "object-m-null": case "object-with-null": return "na\tlegacy has no null-member shape";
                        case "encode-null": stack.Add(null); break;
                        default: return "na\tunknown op " + p[0];
                    }
                }
                if (stack.Count != 1) return "na\tstack " + stack.Count;
                object root = stack[0];
                if (root is Member) return "na\troot is a member";
                string s = BlazonJson.Serialize(root);
                byte[] bytes = Encoding.UTF8.GetBytes(s);
                using (SHA256 h = SHA256.Create())
                {
                    StringBuilder sb = new StringBuilder();
                    foreach (byte x in h.ComputeHash(bytes)) sb.Append(x.ToString("x2"));
                    return "ok\t" + sb + " " + bytes.Length;
                }
            }
            catch (Exception e) { return "error\t" + e.GetType().Name; }
        }

        static object Pop(List<object> s) { object o = s[s.Count - 1]; s.RemoveAt(s.Count - 1); return o; }
        static List<object> PopList(List<object> s, int n) { List<object> l = new List<object>(); for (int i = 0; i < n; i++) l.Add(null); for (int i = n - 1; i >= 0; i--) l[i] = Pop(s); return l; }
        static OrderedMap PopMap(List<object> s, int n)
        {
            Member[] ms = new Member[n];
            for (int i = n - 1; i >= 0; i--) ms[i] = (Member)Pop(s);
            OrderedMap m = new OrderedMap();
            foreach (Member x in ms) m.Add(x.NullKey ? null : x.Key, x.Value);
            return m;
        }
    }
}
