// Blazon.Source.Codec conformance harness. C# 7.0, mscorlib only.
//
// Runs vector programs (tests/vectors/FORMAT.md) through the PUBLIC codec API
// and compares bytes, sizes, exception type and every diagnostic field against
// the expectation recorded in the vector file. Also runs built-in cases that
// only C# source can express (integral promotions, API shape by reflection,
// ownership, CopyTo sentinels, concurrency, iterative deep construction).
//
// Output: one TSV line per executed case to --results, a final
//   summary cases=N passed=N failed=N unexpected=N
// line on stdout, exit 0 only when cases > 0 and failed == unexpected == 0.
// Exit 2 is a setup failure (missing/malformed vector file, bad arguments).
//
// --selftest exercises the comparator against synthetic outcomes and exits 0
// only when every negative sentinel is rejected; it never touches the codec.
//
// Any exception that is not CodecException is reported as "unexpected" with
// its CLR type. Today that is NotImplementedException from the Phase 2
// scaffold: the expected-red missing-primary result.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using Blazon.Source.Codec;

namespace Blazon.Source.Codec.Conformance
{
    sealed class Expectation
    {
        public string Kind; // ok | ok-size | error
        public byte[] Bytes;
        public long Size;
        public string Code, Path, ActualKind, ExpectedRule;
        public long? Limit, Observed;
        public int? Utf16Offset;
    }

    sealed class Case
    {
        public string Id;
        public string Tags;
        public List<string> Program = new List<string>();
        public Expectation Expect;
    }

    sealed class Outcome
    {
        public string Kind; // ok | error | unexpected
        public byte[] Bytes;
        public long Size;
        public string Code, Path, ActualKind, ExpectedRule, Detail;
        public long? Limit, Observed;
        public int? Utf16Offset;
    }

    static class Program
    {
        static int Main(string[] args)
        {
            try
            {
                return Run(args);
            }
            catch (SetupException e)
            {
                Console.Error.WriteLine("setup failure: " + e.Message);
                return 2;
            }
        }

        sealed class SetupException : Exception
        {
            public SetupException(string m) : base(m) { }
        }

        static int Run(string[] args)
        {
            List<string> vectorFiles = new List<string>();
            string results = null;
            string cultures = "invariant";
            string mode = "unspecified";
            string dump = null;
            bool selftest = false;
            for (int i = 0; i < args.Length; i++)
            {
                switch (args[i])
                {
                    case "--vectors": vectorFiles.Add(args[++i]); break;
                    case "--results": results = args[++i]; break;
                    case "--cultures": cultures = args[++i]; break;
                    case "--mode": mode = args[++i]; break;
                    case "--dump": dump = args[++i]; break;
                    case "--selftest": selftest = true; break;
                    default: throw new SetupException("unknown argument " + args[i]);
                }
            }
            if (selftest)
            {
                return SelfTest() ? 0 : 1;
            }
            if (vectorFiles.Count == 0 || results == null)
            {
                throw new SetupException("usage: --vectors FILE [--vectors FILE] --results OUT [--cultures a,b] [--mode dll|source]");
            }
            List<Case> cases = new List<Case>();
            foreach (string f in vectorFiles)
            {
                if (!File.Exists(f)) throw new SetupException("vector file missing: " + f);
                int before = cases.Count;
                Parse(f, cases);
                if (cases.Count == before) throw new SetupException("vector file has zero cases: " + f);
            }
            HashSet<string> completeIds = new HashSet<string>(StringComparer.Ordinal);
            foreach (Case c in cases)
            {
                if (!completeIds.Add(c.Id)) throw new SetupException("duplicate case across files: " + c.Id);
                ValidateProgram(c.Program);
            }
            long total = 0, passed = 0, failed = 0, unexpected = 0;
            StreamWriter dumpWriter = dump == null ? null : new StreamWriter(dump, false, new UTF8Encoding(false));
            using (StreamWriter w = new StreamWriter(results, false, new UTF8Encoding(false)))
            {
                w.NewLine = "\n";
                w.WriteLine("# mode=" + mode + " runtime=" + RuntimeName() + " clr=" + Environment.Version);
                bool firstCulture = true;
                foreach (string cultureName in cultures.Split(','))
                {
                    CultureInfo culture = cultureName == "invariant" ? CultureInfo.InvariantCulture : CultureInfo.GetCultureInfo(cultureName);
                    Thread.CurrentThread.CurrentCulture = culture;
                    Thread.CurrentThread.CurrentUICulture = culture;
                    foreach (Case c in cases)
                    {
                        Outcome o = Execute(c.Program);
                        string verdict = Compare(c.Expect, o);
                        Record(w, c.Id, cultureName, o, verdict, ref total, ref passed, ref failed, ref unexpected);
                        if (dumpWriter != null && firstCulture && o.Kind == "ok")
                        {
                            StringBuilder hex = new StringBuilder(o.Bytes.Length * 2);
                            foreach (byte x in o.Bytes) hex.Append(x.ToString("x2"));
                            dumpWriter.Write(c.Id + "\t" + hex + "\n");
                        }
                    }
                    firstCulture = false;
                    foreach (KeyValuePair<string, Func<Outcome>> b in BuiltIns())
                    {
                        Outcome o;
                        try { o = b.Value(); }
                        catch (CodecException e) { o = FromCodecException(e); }
                        catch (Exception e) { o = Unexpected(e); }
                        string verdict = o.Kind == "ok" ? "pass" : (o.Kind == "unexpected" ? "unexpected" : "fail");
                        Record(w, "builtin-" + b.Key, cultureName, o, verdict, ref total, ref passed, ref failed, ref unexpected);
                    }
                }
            }
            if (dumpWriter != null) dumpWriter.Dispose();
            Console.WriteLine("summary cases=" + total + " passed=" + passed + " failed=" + failed + " unexpected=" + unexpected);
            if (total == 0) { Console.WriteLine("no cases executed"); return 1; }
            return (failed == 0 && unexpected == 0) ? 0 : 1;
        }

        static string RuntimeName()
        {
            Type t = Type.GetType("Mono.Runtime");
            return t != null ? "mono" : "dotnet";
        }

        static void Record(StreamWriter w, string id, string culture, Outcome o, string verdict,
            ref long total, ref long passed, ref long failed, ref long unexpected)
        {
            total++;
            if (verdict == "pass") passed++;
            else if (verdict == "unexpected") unexpected++;
            else failed++;
            string detail;
            if (o.Kind == "ok") detail = "sha256=" + Sha(o.Bytes) + " size=" + o.Size;
            else if (o.Kind == "error") detail = o.Code + " " + o.Path + " " + o.ActualKind + " " + Opt(o.Limit) + " " + Opt(o.Observed) + " " + Opt(o.Utf16Offset) + " " + B64(o.ExpectedRule);
            else detail = o.Detail;
            w.WriteLine(id + "\t" + culture + "\t" + o.Kind + "\t" + verdict + "\t" + detail);
        }

        static string Opt(long? v) { return v.HasValue ? v.Value.ToString(CultureInfo.InvariantCulture) : "-"; }
        static string Opt(int? v) { return v.HasValue ? v.Value.ToString(CultureInfo.InvariantCulture) : "-"; }
        static string B64(string s) { return Convert.ToBase64String(Encoding.UTF8.GetBytes(s ?? "")); }
        static string Sha(byte[] b)
        {
            using (SHA256 h = SHA256.Create())
            {
                byte[] d = h.ComputeHash(b);
                StringBuilder sb = new StringBuilder();
                foreach (byte x in d) sb.Append(x.ToString("x2"));
                return sb.ToString();
            }
        }

        // ---------------------------------------------------------------- parsing
        static void Parse(string path, List<Case> cases)
        {
            Case current = null;
            int lineNo = 0;
            HashSet<string> ids = new HashSet<string>(StringComparer.Ordinal);
            foreach (string raw in File.ReadLines(path))
            {
                lineNo++;
                string line = raw.TrimEnd('\r');
                if (line.Length == 0) continue;
                if (current == null)
                {
                    if (!line.StartsWith("case ", StringComparison.Ordinal)) throw new SetupException(path + ":" + lineNo + ": expected 'case'");
                    string[] parts = line.Split(' ');
                    current = new Case { Id = parts[1], Tags = line.Substring(5) };
                    if (!ids.Add(current.Id)) throw new SetupException(path + ":" + lineNo + ": duplicate case id " + current.Id);
                }
                else if (line == "end")
                {
                    if (current.Expect == null) throw new SetupException(path + ":" + lineNo + ": case without expect");
                    cases.Add(current);
                    current = null;
                }
                else if (line.StartsWith("expect ", StringComparison.Ordinal))
                {
                    current.Expect = ParseExpect(line, path, lineNo);
                }
                else
                {
                    current.Program.Add(line);
                }
            }
            if (current != null) throw new SetupException(path + ": unterminated case " + current.Id);
        }

        static Expectation ParseExpect(string line, string path, int lineNo)
        {
            string[] p = line.Split(' ');
            Expectation e = new Expectation();
            if (p.Length < 3) throw new SetupException(path + ":" + lineNo + ": malformed expect");
            if (p[1] == "ok")
            {
                if (p.Length != 3) throw new SetupException(path + ":" + lineNo + ": malformed expect ok");
                e.Kind = "ok";
                e.Bytes = p[2] == "-" ? new byte[0] : Hex(p[2]);
                return e;
            }
            if (p[1] == "ok-size")
            {
                if (p.Length != 3) throw new SetupException(path + ":" + lineNo + ": malformed expect ok-size");
                e.Kind = "ok-size";
                e.Size = long.Parse(p[2], CultureInfo.InvariantCulture);
                return e;
            }
            if (p[1] != "error" || p.Length != 9) throw new SetupException(path + ":" + lineNo + ": malformed expect");
            e.Kind = "error";
            e.Code = p[2]; e.Path = p[3]; e.ActualKind = p[4];
            e.Limit = p[5] == "-" ? (long?)null : long.Parse(p[5], CultureInfo.InvariantCulture);
            e.Observed = p[6] == "-" ? (long?)null : long.Parse(p[6], CultureInfo.InvariantCulture);
            e.Utf16Offset = p[7] == "-" ? (int?)null : int.Parse(p[7], CultureInfo.InvariantCulture);
            e.ExpectedRule = Encoding.UTF8.GetString(Convert.FromBase64String(p[8]));
            return e;
        }

        // Validate the test input before invoking any absent factory: an early
        // codec refusal must not hide a malformed later instruction.
        static void ValidateProgram(List<string> program)
        {
            List<char> stack = new List<char>();
            try
            {
                foreach (string line in program)
                {
                    string[] p = line.Split(' '); string op = p[0];
                    int arity;
                    switch (op)
                    {
                        case "bool": case "int": case "uint64": case "text": case "text-runs":
                        case "member": case "member-runs": case "member-nullvalue": case "member-nullvalue-runs":
                        case "member-index-repeat": case "null-repeat": case "array": case "object": arity = 2; break;
                        case "array-with-null": case "object-with-null": arity = 3; break;
                        case "null": case "text-null": case "member-nullkey": case "member-nullkey-nullvalue":
                        case "dup": case "array-params-null": case "array-literal-null": case "array-single-null":
                        case "array-x-null": case "object-params-null": case "object-literal-null":
                        case "object-single-null": case "object-var-null": case "object-m-null": case "encode-null": arity = 1; break;
                        default: throw new SetupException("unknown op " + op);
                    }
                    if (p.Length != arity) throw new SetupException("wrong instruction arity " + op);
                    if (op == "bool" && p[1] != "true" && p[1] != "false") throw new SetupException("invalid bool");
                    if (op == "int") long.Parse(p[1], CultureInfo.InvariantCulture);
                    if (op == "uint64") ulong.Parse(p[1], CultureInfo.InvariantCulture);
                    if (op == "text" || op == "member" || op == "member-nullvalue") Units(p[1]);
                    if (op.EndsWith("-runs", StringComparison.Ordinal))
                        foreach (string run in p[1].Split(','))
                        {
                            string[] r = run.Split(':');
                            if (r.Length != 2 || r[0].Length != 4 || int.Parse(r[1], CultureInfo.InvariantCulture) < 0) throw new SetupException("invalid run");
                            Units(r[0]);
                        }
                    if (op == "dup")
                    {
                        if (stack.Count == 0) throw new SetupException("dup underflow");
                        stack.Add(stack[stack.Count - 1]); continue;
                    }
                    if (op == "encode-null")
                    {
                        if (program.Count != 1) throw new SetupException("encode-null must be standalone");
                        stack.Add('v'); continue;
                    }
                    bool collection = op == "array" || op == "object" || op.EndsWith("-with-null", StringComparison.Ordinal);
                    if (collection)
                    {
                        int n = int.Parse(p[1], CultureInfo.InvariantCulture);
                        if (n < 0 || n > stack.Count) throw new SetupException("container stack underflow");
                        if (arity == 3 && (int.Parse(p[2], CultureInfo.InvariantCulture) < 0 || int.Parse(p[2], CultureInfo.InvariantCulture) > n)) throw new SetupException("null insertion index");
                        char want = op.StartsWith("object", StringComparison.Ordinal) ? 'm' : 'v';
                        for (int i = 0; i < n; i++) ValidationPop(stack, want);
                        stack.Add('v'); continue;
                    }
                    if (op == "null-repeat" || op == "member-index-repeat")
                    {
                        int n = int.Parse(p[1], CultureInfo.InvariantCulture);
                        if (n < 0) throw new SetupException("negative repeat");
                        if (op == "member-index-repeat") ValidationPop(stack, 'v');
                        for (int i = 0; i < n; i++) stack.Add(op == "null-repeat" ? 'v' : 'm');
                        continue;
                    }
                    if (op == "member" || op == "member-runs" || op == "member-nullkey" || op == "array-x-null") ValidationPop(stack, 'v');
                    if (op == "object-m-null") ValidationPop(stack, 'm');
                    stack.Add(op.StartsWith("member", StringComparison.Ordinal) ? 'm' : 'v');
                }
                if (stack.Count != 1) throw new SetupException("invalid final stack shape");
            }
            catch (FormatException e) { throw new SetupException("malformed instruction: " + e.Message); }
            catch (OverflowException e) { throw new SetupException("malformed instruction: " + e.Message); }
        }

        static void ValidationPop(List<char> stack, char expected)
        {
            if (stack.Count == 0 || stack[stack.Count - 1] != expected) throw new SetupException("invalid instruction stack type");
            stack.RemoveAt(stack.Count - 1);
        }

        static byte[] Hex(string h)
        {
            byte[] b = new byte[h.Length / 2];
            for (int i = 0; i < b.Length; i++) b[i] = (byte)((Nibble(h[2 * i]) << 4) | Nibble(h[2 * i + 1]));
            return b;
        }

        static int Nibble(char c)
        {
            if (c >= '0' && c <= '9') return c - '0';
            if (c >= 'a' && c <= 'f') return c - 'a' + 10;
            if (c >= 'A' && c <= 'F') return c - 'A' + 10;
            throw new SetupException("bad hex digit " + c);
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
            foreach (string piece in spec.Split(','))
            {
                string[] uc = piece.Split(':');
                sb.Append((char)Convert.ToInt32(uc[0], 16), int.Parse(uc[1], CultureInfo.InvariantCulture));
            }
            return sb.ToString();
        }

        // -------------------------------------------------------------- execution
        static Outcome Execute(List<string> program)
        {
            List<object> stack = new List<object>();
            try
            {
                foreach (string line in program)
                {
                    string[] p = line.Split(' ');
                    switch (p[0])
                    {
                        case "null": stack.Add(JsonValue.Null); break;
                        case "bool": stack.Add(JsonValue.Boolean(p[1] == "true")); break;
                        case "int": stack.Add(JsonValue.Integer(long.Parse(p[1], CultureInfo.InvariantCulture))); break;
                        case "uint64": stack.Add(JsonValue.FromUInt64(ulong.Parse(p[1], CultureInfo.InvariantCulture))); break;
                        case "text": stack.Add(JsonValue.Text(Units(p[1]))); break;
                        case "text-runs": stack.Add(JsonValue.Text(Runs(p[1]))); break;
                        case "text-null": stack.Add(JsonValue.Text((string)null)); break;
                        case "member": { JsonValue v = PopValue(stack); stack.Add(JsonMember.Create(Units(p[1]), v)); break; }
                        case "member-runs": { JsonValue v = PopValue(stack); stack.Add(JsonMember.Create(Runs(p[1]), v)); break; }
                        case "member-nullkey": { JsonValue v = PopValue(stack); stack.Add(JsonMember.Create(null, v)); break; }
                        case "member-nullvalue": stack.Add(JsonMember.Create(Units(p[1]), (JsonValue)null)); break;
                        case "member-nullvalue-runs": stack.Add(JsonMember.Create(Runs(p[1]), (JsonValue)null)); break;
                        case "member-nullkey-nullvalue": stack.Add(JsonMember.Create(null, (JsonValue)null)); break;
                        case "member-index-repeat":
                            {
                                JsonValue v = PopValue(stack);
                                int n = int.Parse(p[1], CultureInfo.InvariantCulture);
                                for (int i = 0; i < n; i++) stack.Add(JsonMember.Create(i.ToString(CultureInfo.InvariantCulture), v));
                                break;
                            }
                        case "dup": stack.Add(stack[stack.Count - 1]); break;
                        case "null-repeat":
                            {
                                JsonValue shared = JsonValue.Null;
                                int n = int.Parse(p[1], CultureInfo.InvariantCulture);
                                for (int i = 0; i < n; i++) stack.Add(shared);
                                break;
                            }
                        case "array": stack.Add(JsonValue.Array(PopValues(stack, int.Parse(p[1], CultureInfo.InvariantCulture)))); break;
                        case "array-params-null": stack.Add(JsonValue.Array((JsonValue[])null)); break;
                        case "array-literal-null": stack.Add(JsonValue.Array(null)); break;
                        case "array-single-null": stack.Add(JsonValue.Array((JsonValue)null)); break;
                        case "array-x-null": { JsonValue x = PopValue(stack); stack.Add(JsonValue.Array(x, null)); break; }
                        case "array-with-null":
                            {
                                JsonValue[] items = PopValues(stack, int.Parse(p[1], CultureInfo.InvariantCulture));
                                int at = int.Parse(p[2], CultureInfo.InvariantCulture);
                                JsonValue[] withNull = new JsonValue[items.Length + 1];
                                Array.Copy(items, 0, withNull, 0, at);
                                withNull[at] = null;
                                Array.Copy(items, at, withNull, at + 1, items.Length - at);
                                stack.Add(JsonValue.Array(withNull));
                                break;
                            }
                        case "object": stack.Add(JsonValue.Object(PopMembers(stack, int.Parse(p[1], CultureInfo.InvariantCulture)))); break;
                        case "object-params-null": stack.Add(JsonValue.Object((JsonMember[])null)); break;
                        case "object-literal-null": stack.Add(JsonValue.Object(null)); break;
                        case "object-single-null": stack.Add(JsonValue.Object((JsonMember)null)); break;
                        case "object-var-null": { JsonMember m = null; stack.Add(JsonValue.Object(m)); break; }
                        case "object-m-null": { JsonMember m = PopMember(stack); stack.Add(JsonValue.Object(m, null)); break; }
                        case "object-with-null":
                            {
                                JsonMember[] items = PopMembers(stack, int.Parse(p[1], CultureInfo.InvariantCulture));
                                int at = int.Parse(p[2], CultureInfo.InvariantCulture);
                                JsonMember[] withNull = new JsonMember[items.Length + 1];
                                Array.Copy(items, 0, withNull, 0, at);
                                withNull[at] = null;
                                Array.Copy(items, at, withNull, at + 1, items.Length - at);
                                stack.Add(JsonValue.Object(withNull));
                                break;
                            }
                        case "encode-null": JsonCodec.Encode(null); return Fail("Encode(null) returned");
                        default: throw new SetupException("unknown op " + p[0]);
                    }
                }
                if (stack.Count != 1) throw new SetupException("program left " + stack.Count + " stack entries");
                JsonValue root = stack[0] as JsonValue;
                if (root == null && stack[0] is JsonMember) return Fail("factory accepted invalid member root");
                if (root == null) return Fail("factory returned null root");
                return EncodeAndCheck(root);
            }
            catch (CodecException e) { return FromCodecException(e); }
            catch (SetupException) { throw; }
            catch (Exception e) { return Unexpected(e); }
        }

        static JsonValue PopValue(List<object> stack)
        {
            object o = stack[stack.Count - 1];
            stack.RemoveAt(stack.Count - 1);
            JsonValue v = o as JsonValue;
            if (v == null) throw new InvalidOperationException("factory did not return a JsonValue");
            return v;
        }

        static JsonMember PopMember(List<object> stack)
        {
            object o = stack[stack.Count - 1];
            stack.RemoveAt(stack.Count - 1);
            JsonMember m = o as JsonMember;
            if (m == null) throw new InvalidOperationException("factory did not return a JsonMember");
            return m;
        }

        static JsonValue[] PopValues(List<object> stack, int n)
        {
            JsonValue[] items = new JsonValue[n];
            for (int i = n - 1; i >= 0; i--) items[i] = PopValue(stack);
            return items;
        }

        static JsonMember[] PopMembers(List<object> stack, int n)
        {
            JsonMember[] items = new JsonMember[n];
            for (int i = n - 1; i >= 0; i--) items[i] = PopMember(stack);
            return items;
        }

        /// Public-boundary checks every accepted root must satisfy.
        static Outcome EncodeAndCheck(JsonValue root)
        {
            int count = root.EncodedByteCount;
            EncodedJson first = JsonCodec.Encode(root);
            EncodedJson second = JsonCodec.Encode(root);
            byte[] a = first.ToArray();
            byte[] b = first.ToArray();
            byte[] c = second.ToArray();
            if (ReferenceEquals(a, b)) return Fail("ToArray returned the same array twice");
            if (a.Length != first.Length || first.Length != count || second.Length != count)
                return Fail("length disagreement count=" + count + " Length=" + first.Length + " ToArray=" + a.Length);
            if (!Same(a, b) || !Same(a, c)) return Fail("repeated encodings differ");
            if (a.Length > 0)
            {
                byte original = a[0];
                a[0] ^= 0xFF;
                byte[] d = first.ToArray();
                if (d[0] != original) return Fail("ToArray mutation leaked into the encoded value");
                a[0] = original;
            }
            byte[] buffer = new byte[a.Length + 7];
            for (int i = 0; i < buffer.Length; i++) buffer[i] = 0xEE;
            first.CopyTo(buffer, 3);
            for (int i = 0; i < 3; i++) if (buffer[i] != 0xEE) return Fail("CopyTo wrote before the destination slice");
            for (int i = 3 + a.Length; i < buffer.Length; i++) if (buffer[i] != 0xEE) return Fail("CopyTo wrote after the destination slice");
            for (int i = 0; i < a.Length; i++) if (buffer[3 + i] != a[i]) return Fail("CopyTo slice differs from ToArray");
            Outcome o = new Outcome { Kind = "ok", Bytes = a, Size = count };
            return o;
        }

        static Outcome Fail(string detail) { return new Outcome { Kind = "unexpected", Detail = "contract-violation " + detail }; }

        static bool Same(byte[] x, byte[] y)
        {
            if (x.Length != y.Length) return false;
            for (int i = 0; i < x.Length; i++) if (x[i] != y[i]) return false;
            return true;
        }

        static Outcome FromCodecException(CodecException e)
        {
            if (e.GetType() != typeof(CodecException)) return Unexpected(e);
            return new Outcome
            {
                Kind = "error", Code = e.Code, Path = e.Path, ActualKind = e.ActualKind, ExpectedRule = e.Expected,
                Limit = e.Limit, Observed = e.Observed, Utf16Offset = e.Utf16Offset,
                Detail = e.ParamName == null ? "" : "paramname-set"
            };
        }

        static Outcome Unexpected(Exception e)
        {
            string prefix = IsPrimaryAbsent(e) ? "PRIMARY_ABSENT " : "";
            return new Outcome { Kind = "unexpected", Detail = prefix + e.GetType().FullName + ": " + e.Message.Replace('\t', ' ').Replace('\n', ' ').Replace('\r', ' ') };
        }

        static bool IsPrimaryAbsent(Exception e)
        {
            const string marker = "Blazon.Source.Codec Phase 3 has not been implemented:";
            Type type = e.GetType();
            return e is NotImplementedException
                && type.FullName == "Blazon.Source.Codec.Phase3AbsentException"
                && type.Assembly == typeof(JsonCodec).Assembly
                && e.Message != null
                && e.Message.StartsWith(marker, StringComparison.Ordinal);
        }

        static void ThrowTestOwnedLookalike()
        {
            throw new NotImplementedException(
                "Blazon.Source.Codec Phase 3 has not been implemented: test lookalike");
        }

        // ------------------------------------------------------------- comparison
        static string Compare(Expectation e, Outcome o)
        {
            if (o.Kind == "unexpected") return "unexpected";
            if (e.Kind == "ok")
            {
                if (o.Kind != "ok") return "fail expected-ok got-error " + o.Code + " " + o.Path;
                if (!Same(e.Bytes, o.Bytes)) return "fail bytes-differ expected=" + e.Bytes.Length + " actual=" + o.Bytes.Length;
                return "pass";
            }
            if (e.Kind == "ok-size")
            {
                if (o.Kind != "ok") return "fail expected-ok got-error " + o.Code + " " + o.Path;
                if (o.Size != e.Size || o.Bytes.Length != e.Size) return "fail size-differs expected=" + e.Size + " actual=" + o.Size;
                return "pass";
            }
            if (o.Kind != "error") return "fail expected-error got-ok";
            if (o.Code != e.Code) return "fail code " + o.Code + "!=" + e.Code;
            if (o.Path != e.Path) return "fail path " + o.Path + "!=" + e.Path;
            if (o.ActualKind != e.ActualKind) return "fail actualkind " + o.ActualKind + "!=" + e.ActualKind;
            if (o.ExpectedRule != e.ExpectedRule) return "fail expected-rule";
            if (o.Limit != e.Limit) return "fail limit " + Opt(o.Limit) + "!=" + Opt(e.Limit);
            if (o.Observed != e.Observed) return "fail observed " + Opt(o.Observed) + "!=" + Opt(e.Observed);
            if (o.Utf16Offset != e.Utf16Offset) return "fail utf16offset " + Opt(o.Utf16Offset) + "!=" + Opt(e.Utf16Offset);
            if (o.Detail == "paramname-set") return "fail paramname-not-null";
            return "pass";
        }

        // -------------------------------------------------------------- self test
        static bool SelfTest()
        {
            int fired = 0, expected = 0;
            Expectation okNull = new Expectation { Kind = "ok", Bytes = Encoding.ASCII.GetBytes("null") };
            Expectation depth = new Expectation { Kind = "error", Code = "codec.depth_limit", Path = "$", ActualKind = "array", ExpectedRule = "container depth <= 64", Limit = 64, Observed = 65 };
            Outcome goodOk = new Outcome { Kind = "ok", Bytes = Encoding.ASCII.GetBytes("null"), Size = 4 };
            Outcome goodErr = new Outcome { Kind = "error", Code = "codec.depth_limit", Path = "$", ActualKind = "array", ExpectedRule = "container depth <= 64", Limit = 64, Observed = 65, Detail = "" };
            Check("positive ok", Compare(okNull, goodOk) == "pass", ref fired, ref expected);
            Check("positive error", Compare(depth, goodErr) == "pass", ref fired, ref expected);
            Check("wrong bytes rejected", Compare(okNull, new Outcome { Kind = "ok", Bytes = Encoding.ASCII.GetBytes("nul"), Size = 3 }) != "pass", ref fired, ref expected);
            Check("swallowed error rejected", Compare(depth, goodOk) != "pass", ref fired, ref expected);
            Check("unexpected ok rejected", Compare(okNull, goodErr) != "pass", ref fired, ref expected);
            Check("wrong observed rejected", Compare(depth, Clone(goodErr, o => o.Observed = 64)) != "pass", ref fired, ref expected);
            Check("wrong limit rejected", Compare(depth, Clone(goodErr, o => o.Limit = null)) != "pass", ref fired, ref expected);
            Check("wrong path rejected", Compare(depth, Clone(goodErr, o => o.Path = "$[0]")) != "pass", ref fired, ref expected);
            Check("wrong kind rejected", Compare(depth, Clone(goodErr, o => o.ActualKind = "object")) != "pass", ref fired, ref expected);
            Check("extra utf16offset rejected", Compare(depth, Clone(goodErr, o => o.Utf16Offset = 0)) != "pass", ref fired, ref expected);
            Check("wrong rule rejected", Compare(depth, Clone(goodErr, o => o.ExpectedRule = "x")) != "pass", ref fired, ref expected);
            Check("paramname rejected", Compare(depth, Clone(goodErr, o => o.Detail = "paramname-set")) != "pass", ref fired, ref expected);
            Check("unexpected exception not a pass", Compare(okNull, new Outcome { Kind = "unexpected", Detail = "System.NotImplementedException" }) == "unexpected", ref fired, ref expected);
            try { ThrowTestOwnedLookalike(); }
            catch (Exception e) { Check("test-owned absent-marker lookalike rejected", !IsPrimaryAbsent(e), ref fired, ref expected); }
            try { if (JsonValue.Null == null) Check("implemented Null must be non-null", false, ref fired, ref expected); }
            catch (Exception e) { Check("scaffold absence marker and origin accepted", IsPrimaryAbsent(e), ref fired, ref expected); }
            Check("ok-size mismatch rejected", Compare(new Expectation { Kind = "ok-size", Size = 5 }, goodOk) != "pass", ref fired, ref expected);
            // zero-case and malformed vector files are setup failures, not passes
            string dir = Path.Combine(Path.GetTempPath(), "blazon-codec-selftest-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            try
            {
                string empty = Path.Combine(dir, "empty.vec");
                File.WriteAllText(empty, "");
                List<Case> cases = new List<Case>();
                Parse(empty, cases);
                Check("empty vector file yields zero cases", cases.Count == 0, ref fired, ref expected);
                string malformed = Path.Combine(dir, "bad.vec");
                File.WriteAllText(malformed, "case x\nnull\nexpect ok\n");
                bool threw = false;
                try { Parse(malformed, new List<Case>()); } catch (SetupException) { threw = true; }
                Check("malformed vector file rejected", threw, ref fired, ref expected);
                string dup = Path.Combine(dir, "dup.vec");
                File.WriteAllText(dup, "case x\nnull\nexpect ok 6e756c6c\nend\ncase x\nnull\nexpect ok 6e756c6c\nend\n");
                threw = false;
                try { Parse(dup, new List<Case>()); } catch (SetupException) { threw = true; }
                Check("duplicate case id rejected", threw, ref fired, ref expected);
            }
            finally { Directory.Delete(dir, true); }
            Console.WriteLine("selftest checks=" + expected + " fired=" + fired);
            return fired == expected && expected > 0;
        }

        static Outcome Clone(Outcome o, Action<Outcome> edit)
        {
            Outcome c = new Outcome { Kind = o.Kind, Bytes = o.Bytes, Size = o.Size, Code = o.Code, Path = o.Path, ActualKind = o.ActualKind, ExpectedRule = o.ExpectedRule, Limit = o.Limit, Observed = o.Observed, Utf16Offset = o.Utf16Offset, Detail = o.Detail };
            edit(c);
            return c;
        }

        static void Check(string name, bool condition, ref int fired, ref int expected)
        {
            expected++;
            if (condition) fired++;
            Console.WriteLine((condition ? "ok   " : "FAIL ") + name);
        }

        // ------------------------------------------------------------- built-ins
        static IEnumerable<KeyValuePair<string, Func<Outcome>>> BuiltIns()
        {
            yield return new KeyValuePair<string, Func<Outcome>>("promotion-char-7", () => ExpectBytes(JsonValue.Integer('7'), "55"));
            yield return new KeyValuePair<string, Func<Outcome>>("promotion-byte-max", () => ExpectBytes(JsonValue.Integer(byte.MaxValue), "255"));
            yield return new KeyValuePair<string, Func<Outcome>>("promotion-sbyte-min", () => ExpectBytes(JsonValue.Integer(sbyte.MinValue), "-128"));
            yield return new KeyValuePair<string, Func<Outcome>>("promotion-short-min", () => ExpectBytes(JsonValue.Integer(short.MinValue), "-32768"));
            yield return new KeyValuePair<string, Func<Outcome>>("promotion-ushort-max", () => ExpectBytes(JsonValue.Integer(ushort.MaxValue), "65535"));
            yield return new KeyValuePair<string, Func<Outcome>>("promotion-int-min", () => ExpectBytes(JsonValue.Integer(int.MinValue), "-2147483648"));
            yield return new KeyValuePair<string, Func<Outcome>>("promotion-uint-max", () => ExpectBytes(JsonValue.Integer(uint.MaxValue), "4294967295"));
            yield return new KeyValuePair<string, Func<Outcome>>("culture-integer-grouping-free", () => ExpectBytes(JsonValue.Integer(-1234567890123L), "-1234567890123"));
            yield return new KeyValuePair<string, Func<Outcome>>("culture-custom-negative-sign", () =>
            {
                CultureInfo previous = Thread.CurrentThread.CurrentCulture;
                CultureInfo custom = (CultureInfo)CultureInfo.InvariantCulture.Clone();
                custom.NumberFormat.NegativeSign = "NEG";
                try
                {
                    Thread.CurrentThread.CurrentCulture = custom;
                    return ExpectBytes(JsonValue.Integer(-123), "-123");
                }
                finally { Thread.CurrentThread.CurrentCulture = previous; }
            });
            yield return new KeyValuePair<string, Func<Outcome>>("api-shape", ApiShape);
            yield return new KeyValuePair<string, Func<Outcome>>("constants", () =>
            {
                int maxBytes = JsonCodec.MaxEncodedBytes;
                int maxDepth = JsonCodec.MaxDepth;
                return maxBytes == 1048576 && maxDepth == 64 ? Ok() : Fail("constants differ");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("source-array-mutation-after-construction", () =>
            {
                JsonValue[] src = { JsonValue.Integer(1), JsonValue.Integer(2) };
                JsonValue v = JsonValue.Array(src);
                src[0] = JsonValue.Integer(9);
                src[1] = null;
                return ExpectBytes(v, "[1,2]");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("member-array-mutation-after-construction", () =>
            {
                JsonMember[] src = { JsonMember.Create("a", JsonValue.Integer(1)) };
                JsonValue v = JsonValue.Object(src);
                src[0] = null;
                return ExpectBytes(v, "{\"a\":1}");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("null-placeholder-then-fixed", () =>
            {
                JsonValue[] src = { JsonValue.Integer(1), null };
                Outcome first = ExpectError(() => JsonValue.Array(src), "codec.null_argument", "$[1]", "null-reference", null, null, null);
                if (first.Kind != "ok") return first;
                src[1] = JsonValue.Integer(2);
                return ExpectBytes(JsonValue.Array(src), "[1,2]");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("failure-leaves-previous-value-usable", () =>
            {
                JsonValue keep = JsonValue.Array(JsonValue.Integer(1));
                byte[] before = JsonCodec.Encode(keep).ToArray();
                Outcome e = ExpectError(() => JsonValue.Object(JsonMember.Create("x", keep), JsonMember.Create("x", keep)), "codec.duplicate_key", "$.members[1].key", "text", null, null, null);
                if (e.Kind != "ok") return e;
                byte[] after = JsonCodec.Encode(keep).ToArray();
                return Same(before, after) ? Ok() : Fail("previous value changed after a failed call");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("copyto-invalid-arguments-no-partial-write", () =>
            {
                EncodedJson e = JsonCodec.Encode(JsonValue.Text("abcdef"));
                byte[] buf = new byte[e.Length + 2];
                for (int i = 0; i < buf.Length; i++) buf[i] = 0xEE;
                if (!Throws<ArgumentNullException>(() => e.CopyTo(null, 0))) return Fail("CopyTo(null) did not throw ArgumentNullException");
                if (!Throws<ArgumentOutOfRangeException>(() => e.CopyTo(buf, -1))) return Fail("CopyTo offset -1 did not throw ArgumentOutOfRangeException");
                if (!Throws<ArgumentOutOfRangeException>(() => e.CopyTo(buf, buf.Length + 1))) return Fail("CopyTo offset past end did not throw ArgumentOutOfRangeException");
                if (!Throws<ArgumentException>(() => e.CopyTo(buf, 3))) return Fail("CopyTo with insufficient remaining capacity did not throw ArgumentException");
                if (!Throws<ArgumentException>(() => e.CopyTo(new byte[e.Length - 1], 0))) return Fail("CopyTo short destination did not throw ArgumentException");
                foreach (byte b in buf) if (b != 0xEE) return Fail("partial write on invalid CopyTo");
                e.CopyTo(buf, 2);
                if (buf[0] != 0xEE || buf[1] != 0xEE) return Fail("CopyTo wrote outside slice");
                byte[] viaArray = e.ToArray();
                for (int i = 0; i < viaArray.Length; i++) if (buf[2 + i] != viaArray[i]) return Fail("CopyTo content differs");
                return Ok();
            });
            yield return new KeyValuePair<string, Func<Outcome>>("copyto-exact-fit-offset-zero", () =>
            {
                EncodedJson e = JsonCodec.Encode(JsonValue.Null);
                byte[] buf = new byte[4];
                e.CopyTo(buf, 0);
                return Encoding.ASCII.GetString(buf) == "null" ? Ok() : Fail("exact-fit CopyTo wrong");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("encoded-result-survives-next-equal-length-encode", () =>
            {
                byte[] expected = Encoding.ASCII.GetBytes("\"aaaa\"");
                EncodedJson first = JsonCodec.Encode(JsonValue.Text("aaaa"));
                if (first.Length != expected.Length || !Same(first.ToArray(), expected)) return Fail("first retained result bytes differ");
                EncodedJson second = JsonCodec.Encode(JsonValue.Text("bbbb"));
                if (second.Length != expected.Length || !Same(second.ToArray(), Encoding.ASCII.GetBytes("\"bbbb\""))) return Fail("second equal-length result bytes differ");
                if (first.Length != expected.Length || !Same(first.ToArray(), expected)) return Fail("retained result changed after equal-length Encode");
                byte[] copied = new byte[expected.Length];
                first.CopyTo(copied, 0);
                return Same(copied, expected) ? Ok() : Fail("retained CopyTo changed after equal-length Encode");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("concurrent-encode-identical", () =>
            {
                JsonValue v = JsonValue.Object(JsonMember.Create("k", JsonValue.Array(JsonValue.Text("x\uD800y"), JsonValue.Integer(-5))));
                byte[] reference = JsonCodec.Encode(v).ToArray();
                int bad = 0;
                Thread[] threads = new Thread[8];
                for (int t = 0; t < threads.Length; t++)
                {
                    threads[t] = new Thread(() =>
                    {
                        for (int i = 0; i < 200; i++)
                        {
                            if (!Same(JsonCodec.Encode(v).ToArray(), reference) || v.EncodedByteCount != reference.Length) Interlocked.Increment(ref bad);
                        }
                    });
                    threads[t].Start();
                }
                foreach (Thread t in threads) t.Join();
                return bad == 0 ? Ok() : Fail("concurrent encodes differed " + bad + " times");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("deep-iterative-64-ok-65-refused-repeatedly", () =>
            {
                JsonValue v = JsonValue.Integer(1);
                for (int i = 0; i < 64; i++) v = JsonValue.Array(v);
                if (v.EncodedByteCount != 129) return Fail("depth-64 size " + v.EncodedByteCount);
                for (int i = 0; i < 10000; i++)
                {
                    Outcome o = ExpectError(() => JsonValue.Array(v), "codec.depth_limit", "$", "array", 64, 65, null);
                    if (o.Kind != "ok") return o;
                }
                Outcome o2 = ExpectError(() => JsonValue.Object(JsonMember.Create("k", v)), "codec.depth_limit", "$", "object", 64, 65, null);
                if (o2.Kind != "ok") return o2;
                return JsonCodec.Encode(v).Length == 129 ? Ok() : Fail("depth-64 value unusable after refusals");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("exception-exact-type-and-no-input-echo", () =>
            {
                try { JsonMember.Create("SECRETSECRETSECRET\uD800", JsonValue.Null); }
                catch (CodecException e)
                {
                    if (e.GetType() != typeof(CodecException)) return Fail("subclass thrown");
                    if (e.ParamName != null) return Fail("ParamName not null");
                    if (string.IsNullOrEmpty(e.Message)) return Fail("empty Message");
                    if (e.Message.Contains("SECRETSECRETSECRET")) return Fail("diagnostic echoes caller text");
                    if (e.Code != "codec.key_unicode" || e.Utf16Offset != 18) return Fail("wrong diagnostic " + e.Code + " " + Opt(e.Utf16Offset));
                    return Ok();
                }
                return Fail("no exception");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("codec-exception-is-argument-exception", () =>
            {
                try { JsonValue.Text(null); }
                catch (ArgumentException e) { return e is CodecException ? Ok() : Fail("not CodecException"); }
                return Fail("no exception");
            });
            yield return new KeyValuePair<string, Func<Outcome>>("shared-subtree-legal-and-counted", () =>
            {
                JsonValue leaf = JsonValue.Text("ab");
                JsonValue pair = JsonValue.Array(leaf, leaf);
                JsonValue quad = JsonValue.Array(pair, pair);
                return quad.EncodedByteCount == 25 ? ExpectBytes(quad, "[[\"ab\",\"ab\"],[\"ab\",\"ab\"]]") : Fail("shared subtree size " + quad.EncodedByteCount);
            });
            yield return new KeyValuePair<string, Func<Outcome>>("maximum-array-element-count", () =>
            {
                JsonValue zero = JsonValue.Integer(0);
                JsonValue[] items = new JsonValue[524287];
                for (int i = 0; i < items.Length; i++) items[i] = zero;
                JsonValue value = JsonValue.Array(items);
                Outcome result = EncodeAndCheck(value);
                if (result.Kind != "ok") return result;
                if (result.Size != 1048575 || result.Bytes.Length != 1048575) return Fail("maximum array size");
                for (int i = 0; i < result.Bytes.Length; i++)
                {
                    byte expected = i == 0 ? (byte)'[' : i == 1048574 ? (byte)']' : i % 2 == 1 ? (byte)'0' : (byte)',';
                    if (result.Bytes[i] != expected) return Fail("maximum array byte " + i);
                }
                return Ok();
            });
        }

        static Outcome Ok() { return new Outcome { Kind = "ok", Bytes = new byte[0], Size = 0 }; }

        static Outcome ExpectBytes(JsonValue v, string ascii)
        {
            Outcome o = EncodeAndCheck(v);
            if (o.Kind != "ok") return o;
            return Same(o.Bytes, Encoding.ASCII.GetBytes(ascii)) ? Ok() : Fail("expected " + ascii + " got " + Encoding.UTF8.GetString(o.Bytes));
        }

        static Outcome ExpectError(Func<object> call, string code, string path, string kind, long? limit, long? observed, int? offset)
        {
            try { call(); }
            catch (CodecException e)
            {
                if (e.GetType() != typeof(CodecException)) return Fail("subclass thrown");
                string rule = code == "codec.null_argument" ? "non-null CLR reference"
                    : code == "codec.duplicate_key" ? "ordinal-unique object keys"
                    : code == "codec.depth_limit" ? "container depth <= 64" : null;
                if (e.ParamName != null || e.Expected != rule) return Fail("argument diagnostic shape");
                if (e.Code != code || e.Path != path || e.ActualKind != kind || e.Limit != limit || e.Observed != observed || e.Utf16Offset != offset)
                    return new Outcome { Kind = "error", Code = e.Code, Path = e.Path, ActualKind = e.ActualKind, ExpectedRule = e.Expected, Limit = e.Limit, Observed = e.Observed, Utf16Offset = e.Utf16Offset, Detail = "" };
                return Ok();
            }
            return new Outcome { Kind = "error", Code = "none", Path = "-", ActualKind = "-", ExpectedRule = "", Detail = "" };
        }

        static bool Throws<T>(Action a) where T : Exception
        {
            try { a(); }
            catch (Exception e) { return e.GetType() == typeof(T); }
            return false;
        }

        static Outcome ApiShape()
        {
            BindingFlags declared = BindingFlags.Public | BindingFlags.Static | BindingFlags.Instance | BindingFlags.DeclaredOnly;
            Type[] closed = { typeof(JsonValue), typeof(JsonMember), typeof(EncodedJson), typeof(JsonCodec), typeof(CodecException) };
            string[][] allowed = {
                new[] { "get_Null", "get_EncodedByteCount", "Boolean", "Integer", "FromUInt64", "Text", "Array", "Object", "Null", "EncodedByteCount" },
                new[] { "Create" },
                new[] { "Length", "get_Length", "ToArray", "CopyTo" },
                new[] { "MaxEncodedBytes", "MaxDepth", "Encode" },
                new[] { "Code", "Path", "Expected", "ActualKind", "Limit", "Observed", "Utf16Offset",
                        "get_Code", "get_Path", "get_Expected", "get_ActualKind", "get_Limit", "get_Observed", "get_Utf16Offset" }
            };
            for (int i = 0; i < closed.Length; i++)
            {
                foreach (MemberInfo member in closed[i].GetMembers(declared))
                {
                    MethodInfo method = member as MethodInfo;
                    if (method != null && method.IsVirtual && method.GetBaseDefinition().DeclaringType == typeof(object)) continue;
                    if (Array.IndexOf(allowed[i], member.Name) < 0) return Fail("extra public member " + closed[i].Name + "." + member.Name);
                    if (member is FieldInfo && closed[i] != typeof(JsonCodec)) return Fail("public mutable field");
                }
                if (closed[i] != typeof(CodecException))
                    foreach (ConstructorInfo ctor in closed[i].GetConstructors(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance))
                        if (!ctor.IsPrivate) return Fail("non-private value constructor " + closed[i].Name);
                foreach (PropertyInfo property in closed[i].GetProperties(declared))
                    if (property.CanWrite || property.GetIndexParameters().Length != 0) return Fail("mutable/indexed property");
            }
            BindingFlags pub = BindingFlags.Public | BindingFlags.Static | BindingFlags.DeclaredOnly;
            Type jv = typeof(JsonValue), jm = typeof(JsonMember), ej = typeof(EncodedJson), jc = typeof(JsonCodec), ce = typeof(CodecException);
            if (!jv.IsSealed || !jm.IsSealed || !ej.IsSealed || !ce.IsSealed) return Fail("a public type is not sealed");
            if (!jc.IsAbstract || !jc.IsSealed) return Fail("JsonCodec is not static");
            if (jv.GetConstructors().Length != 0 || jm.GetConstructors().Length != 0 || ej.GetConstructors().Length != 0) return Fail("public constructor exposed");
            if (ce.GetConstructors().Length != 0) return Fail("CodecException has a public constructor");
            if (ce.BaseType != typeof(ArgumentException)) return Fail("CodecException base is " + ce.BaseType);
            if (jv.GetInterfaces().Length != 0) return Fail("JsonValue implements an interface");
            // No accepting API for float, decimal, arbitrary object, dictionary,
            // enumerable, byte container or raw JSON on the construction/encode
            // surface. The contract's own typed params arrays
            // (JsonValue[], JsonMember[]) and string are arrays/enumerables in
            // CLR terms and are the permitted exceptions; EncodedJson's output
            // surface is pinned separately below, so its CopyTo(byte[], int) is
            // not a byte-container input.
            Type[] forbidden = { typeof(double), typeof(float), typeof(decimal), typeof(object), typeof(System.Collections.IEnumerable), typeof(byte[]), typeof(System.Collections.Generic.IDictionary<string, object>) };
            Type[] permittedArrays = { typeof(JsonValue[]), typeof(JsonMember[]), typeof(string) };
            foreach (Type t in new[] { jv, jm, jc })
            {
                foreach (MethodInfo m in t.GetMethods(BindingFlags.Public | BindingFlags.Static | BindingFlags.Instance))
                {
                    if (m.DeclaringType != t || (m.IsVirtual && m.GetBaseDefinition().DeclaringType == typeof(object))) continue;
                    foreach (ParameterInfo p in m.GetParameters())
                    {
                        if (Array.IndexOf(permittedArrays, p.ParameterType) >= 0) continue;
                        foreach (Type f in forbidden)
                            if (p.ParameterType == f || (f.IsInterface && f.IsAssignableFrom(p.ParameterType)))
                                return Fail(t.Name + "." + m.Name + " accepts " + p.ParameterType.Name);
                    }
                }
            }
            int jvFactories = 0;
            foreach (MethodInfo m in jv.GetMethods(pub)) if (!m.IsSpecialName) jvFactories++;
            if (jvFactories != 6) return Fail("JsonValue exposes " + jvFactories + " public static methods (expected Boolean, Integer, FromUInt64, Text, Array, Object)");
            MethodInfo[] ejInstance = Array.FindAll(ej.GetMethods(BindingFlags.Public | BindingFlags.Instance | BindingFlags.DeclaredOnly), m => !(m.IsVirtual && m.GetBaseDefinition().DeclaringType == typeof(object)));
            if (ejInstance.Length != 3 || ej.GetMethods(pub).Length != 0) return Fail("EncodedJson exposes " + ejInstance.Length + " public instance methods (expected get_Length, ToArray, CopyTo) and " + ej.GetMethods(pub).Length + " static");
            if (jv.GetMethod("Boolean", new[] { typeof(bool) }) == null) return Fail("Boolean(bool) missing");
            if (jv.GetMethod("Integer", new[] { typeof(long) }) == null) return Fail("Integer(long) missing");
            if (jv.GetMethod("FromUInt64", new[] { typeof(ulong) }) == null) return Fail("FromUInt64(ulong) missing");
            if (jv.GetMethod("Text", new[] { typeof(string) }) == null) return Fail("Text(string) missing");
            if (jv.GetMethod("Array", new[] { typeof(JsonValue[]) }) == null || !jv.GetMethod("Array", new[] { typeof(JsonValue[]) }).GetParameters()[0].IsDefined(typeof(ParamArrayAttribute), false)) return Fail("Array(params JsonValue[]) missing");
            if (jv.GetMethod("Object", new[] { typeof(JsonMember[]) }) == null || !jv.GetMethod("Object", new[] { typeof(JsonMember[]) }).GetParameters()[0].IsDefined(typeof(ParamArrayAttribute), false)) return Fail("Object(params JsonMember[]) missing");
            PropertyInfo nullProp = jv.GetProperty("Null", BindingFlags.Public | BindingFlags.Static);
            if (nullProp == null || nullProp.PropertyType != jv || nullProp.CanWrite) return Fail("Null property shape");
            PropertyInfo countProp = jv.GetProperty("EncodedByteCount", BindingFlags.Public | BindingFlags.Instance);
            if (countProp == null || countProp.PropertyType != typeof(int) || countProp.CanWrite) return Fail("EncodedByteCount shape");
            if (jm.GetMethods(pub).Length != 1 || jm.GetMethod("Create", new[] { typeof(string), typeof(JsonValue) }) == null) return Fail("JsonMember.Create shape");
            if (jm.GetProperties().Length != 0) return Fail("JsonMember exposes properties");
            if (jc.GetMethods(pub).Length != 1 || jc.GetMethod("Encode", new[] { typeof(JsonValue) }) == null || jc.GetMethod("Encode").ReturnType != ej) return Fail("JsonCodec.Encode shape");
            FieldInfo maxBytes = jc.GetField("MaxEncodedBytes"), maxDepth = jc.GetField("MaxDepth");
            if (maxBytes == null || !maxBytes.IsLiteral || maxBytes.FieldType != typeof(int) || (int)maxBytes.GetRawConstantValue() != 1048576) return Fail("MaxEncodedBytes const shape");
            if (maxDepth == null || !maxDepth.IsLiteral || maxDepth.FieldType != typeof(int) || (int)maxDepth.GetRawConstantValue() != 64) return Fail("MaxDepth const shape");
            PropertyInfo len = ej.GetProperty("Length");
            if (len == null || len.PropertyType != typeof(int) || len.CanWrite) return Fail("EncodedJson.Length shape");
            if (ej.GetMethod("ToArray", Type.EmptyTypes) == null || ej.GetMethod("ToArray", Type.EmptyTypes).ReturnType != typeof(byte[])) return Fail("ToArray shape");
            if (ej.GetMethod("CopyTo", new[] { typeof(byte[]), typeof(int) }) == null) return Fail("CopyTo shape");
            if (ej.GetFields(BindingFlags.Public | BindingFlags.Instance).Length != 0) return Fail("EncodedJson exposes a field");
            string[][] props = { new[] { "Code", "System.String" }, new[] { "Path", "System.String" }, new[] { "Expected", "System.String" }, new[] { "ActualKind", "System.String" },
                new[] { "Limit", "System.Nullable`1[System.Int64]" }, new[] { "Observed", "System.Nullable`1[System.Int64]" }, new[] { "Utf16Offset", "System.Nullable`1[System.Int32]" } };
            foreach (string[] p in props)
            {
                PropertyInfo pi = ce.GetProperty(p[0]);
                if (pi == null || pi.PropertyType.ToString() != p[1] || pi.CanWrite) return Fail("CodecException." + p[0] + " shape");
            }
            foreach (Type t in closed)
                foreach (MethodInfo m in t.GetMethods(declared))
                {
                    if (m.IsVirtual && m.GetBaseDefinition().DeclaringType == typeof(object)) continue;
                    Type expectedReturn = t == jv ? (m.Name == "get_EncodedByteCount" ? typeof(int) : jv)
                        : t == jm ? jm : t == jc ? ej : t == ej ? (m.Name == "get_Length" ? typeof(int) : m.Name == "ToArray" ? typeof(byte[]) : typeof(void))
                        : ce.GetProperty(m.Name.Substring(4)).PropertyType;
                    bool expectedStatic = t == jm || t == jc || (t == jv && m.Name != "get_EncodedByteCount");
                    if (m.ReturnType != expectedReturn || m.IsStatic != expectedStatic || m.IsGenericMethod)
                        return Fail("method return/static shape " + t.Name + "." + m.Name);
                }
            return Ok();
        }
    }
}
