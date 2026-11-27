"""Bounded repair discriminators against disposable implemented-source copies.

Only the parse-before-absence control introduces an explicit test-owned absence
fixture. No installed-package control loads source from Git history.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

TESTS = Path(__file__).resolve().parents[1]
CODEC = TESTS.parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS / "vectors"))
from decoded_model import program_model, strict_decode_model
import build_corpus


def replace_exact(source, old, new, expected=1):
    actual = source.count(old)
    if actual != expected:
        raise ValueError("source substitution matched %d times, expected %d: %r" % (actual, expected, old))
    return source.replace(old, new)


def main():
    work = Path(sys.argv[1]) / "repair-controls"
    work.mkdir(parents=True, exist_ok=True)
    refs = Path(os.environ.get("CODEC_REFERENCE_DIR", "/usr/lib/mono/4.8-api")).resolve()
    count = 0

    def check(name, condition):
        nonlocal count
        if not condition: raise AssertionError(name)
        count += 1
        print("ok   " + name, flush=True)

    def run(name, args):
        command = ["timeout", "-k", "2s", "30s"] + list(map(str, args))
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=35)
        (work / (name + ".log")).write_bytes(result.stdout)
        with (work / "commands.jsonl").open("a") as fh:
            fh.write(json.dumps({"command":command,"exit":result.returncode,"log":name + ".log"}) + "\n")
        return result.returncode, result.stdout.decode("utf-8", "replace")

    # Container identity is independent of wire encoding policy.
    check("decoded model distinguishes boolean and integer", strict_decode_model(b"true") != program_model(["int 1"]))
    for raw in (b'{}', b'[]', b'{"x":{},"y":[]}', b'[["x",1],["y",{}]]'):
        value = json.loads(raw, object_pairs_hook=build_corpus._pairs_hook)
        program = []
        build_corpus.to_program(value, program)
        check("corpus container identity " + raw.decode(), program_model(program) == strict_decode_model(raw))
    check("hand-derived shared subtree size", len(b'[["ab","ab"],["ab","ab"]]') == 2 + 1 + 2*(2+1+4+4) == 25)

    canonical = {p.name:p.read_text() for p in (CODEC / "src").glob("*.cs")}
    for source in ("missing", "anchor anchor"):
        try:
            replace_exact(source, "anchor", "changed")
        except ValueError:
            rejected = True
        else:
            rejected = False
        check("substitution refuses %d matches" % source.count("anchor"), rejected)
    vector = work / "cases.vec"
    vector.write_text("case bad-member error\nnull\nmember d800\nexpect error codec.key_unicode $.key text - - 0 dmFsaWQ=\nend\n"
                      "case bad-encode error\nencode-null\nexpect error codec.null_argument $ null-reference - - - dmFsaWQ=\nend\n"
                      "case following ok\nnull\nexpect ok 6e756c6c\nend\n")

    def compile_run(name, changes):
        directory = work / name; directory.mkdir(exist_ok=True)
        sources = dict(canonical)
        for file, edits in changes.items():
            for old, new in edits:
                sources[file] = replace_exact(sources[file], old, new)
                print("substitution %s %s matches=1" % (name, file), flush=True)
        for file, source in sources.items(): (directory / file).write_text(source)
        exe = directory / "probe.exe"
        args = ["mcs", "-langversion:7", "-nostdlib", "-r:" + str(refs / "mscorlib.dll"),
                "-r:" + str(refs / "System.dll"), "-r:" + str(refs / "System.Core.dll"), "-out:" + str(exe),
                TESTS / "harness" / "Conformance.cs"] + list(directory.glob("*.cs"))
        rc, output = run(name + "-compile", args)
        check(name + " compiled", rc == 0)
        result = directory / "result.tsv"
        rc, output = run(name + "-run", ["mono", exe, "--vectors", vector, "--results", result])
        rows = [line.split("\t") for line in result.read_text().splitlines() if not line.startswith("#")]
        required = {"bad-member", "bad-encode", "following"} | set((TESTS / "builtin-inventory.txt").read_text().splitlines())
        passed = sum(r[3] == "pass" for r in rows)
        unexpected = sum(r[3] == "unexpected" for r in rows)
        summary = re.findall(r"^summary cases=(\d+) passed=(\d+) failed=(\d+) unexpected=(\d+)$", output, re.M)
        check(name + " complete inventory and semantic exit", rc == 1
              and all(len(r) == 5 and r[1] == "invariant" for r in rows)
              and len(rows) == len(required) and {r[0] for r in rows} == required
              and summary == [tuple(map(str, (len(rows), passed, len(rows)-passed-unexpected, unexpected)))])
        return rows

    value_class = "    public sealed class JsonValue\n    {"
    exposed = compile_run("exposed-children", {"JsonValue.cs": [(value_class, value_class + "\n        public JsonValue[] ExposedChildren;")]})
    check("exposed children rejected", next(r for r in exposed if r[0] == "builtin-api-shape")[3] != "pass")
    legal = compile_run("object-overrides", {"JsonValue.cs": [(value_class, value_class + "\n        public override bool Equals(object other) { return ReferenceEquals(this, other); }\n        public override int GetHashCode() { return base.GetHashCode(); }\n        public override string ToString() { return base.ToString(); }")]})
    check("genuine Object overrides permitted", next(r for r in legal if r[0] == "builtin-api-shape")[3] == "pass")
    accepted = compile_run("accept-invalid", {
        "JsonMember.cs": [('            if (key == null)', "            if (key != null && key.Length == 1 && key[0] == '\\uD800') return null;\n            if (key == null)")],
        "JsonCodec.cs": [('throw CodecErrors.NullArgument("$");', 'return null;')]})
    for cid in ("bad-member", "bad-encode"):
        row = next(r for r in accepted if r[0] == cid)
        check(cid + " is semantic, not setup or absence", row[2:4] == ["unexpected", "unexpected"] and row[4].startswith("contract-violation"))

    absence = compile_run("test-owned-absence", {"JsonValue.cs": [
        ("namespace Blazon.Source.Codec\n{", '''namespace Blazon.Source.Codec
{
    // Test-owned origin fixture, present only in this disposable control build.
    internal sealed class Phase3AbsentException : NotImplementedException
    {
        internal Phase3AbsentException() : base("Blazon.Source.Codec Phase 3 has not been implemented: JsonValue.Null") { }
    }'''),
        ("                return NullValue;", "                if (NullValue != null) throw new Phase3AbsentException();\n                return NullValue;")]})
    row = next(r for r in absence if r[0] == "following")
    check("test-owned absence fixture reaches exact origin classifier", row[2:4] == ["unexpected", "unexpected"]
          and row[4] == "PRIMARY_ABSENT Blazon.Source.Codec.Phase3AbsentException: Blazon.Source.Codec Phase 3 has not been implemented: JsonValue.Null")
    rc, output = run("absence-selftest", ["mono", work/"test-owned-absence"/"probe.exe", "--selftest"])
    check("absence origin and test-owned lookalike selftests both fire", rc == 0 and "selftest checks=19 fired=19" in output)
    malformed = work / "malformed.vec"
    malformed.write_text("case would-be-absent\nnull\nexpect ok 6e756c6c\nend\ncase malformed error\nnull\nunknown-op\nexpect ok 6e756c6c\nend\n")
    rc, output = run("malformed-before-absence", ["mono", work/"test-owned-absence"/"probe.exe", "--vectors", malformed, "--results", work/"malformed.tsv"])
    check("malformed later operation remains setup failure", rc == 2 and "unknown op" in output)
    # Invoke the harness's exact-type helper without implementing any codec.
    probe = work / "Exact.cs"
    probe.write_text('''using System; using System.Reflection;
class Exact { static int Main() {
 var asm=Assembly.LoadFrom(Environment.GetCommandLineArgs()[1]);
 var p=asm.GetType("Blazon.Source.Codec.Conformance.Program");
 var m=p.GetMethod("Throws",BindingFlags.Static|BindingFlags.NonPublic);
 Type[] types={typeof(ArgumentException),typeof(ArgumentNullException),typeof(ArgumentOutOfRangeException)};
 Exception[] errors={new ArgumentException(),new ArgumentNullException(),new ArgumentOutOfRangeException()};
 for(int i=0;i<3;i++) for(int j=0;j<3;j++) {
  Exception e=errors[j]; Action a=()=>{throw e;};
  bool b=(bool)m.MakeGenericMethod(types[i]).Invoke(null,new object[]{a}); if(b!=(i==j))return 1;
 } return 0; } }
''')
    rc, _ = run("exact-compile", ["mcs", "-nostdlib", "-r:"+str(refs/"mscorlib.dll"), "-out:"+str(work/"Exact.exe"), probe])
    check("exact helper probe compiled", rc == 0)
    rc, _ = run("exact-run", ["mono", work/"Exact.exe", work/"object-overrides"/"probe.exe"])
    check("all standard argument siblings checked exactly", rc == 0)

    rc, _ = run("invalid-reference", ["env", "CODEC_REFERENCE_DIR="+str(work/"missing"), "sh", TESTS/"compile-negative"/"run.sh", work/"object-overrides"/"probe.exe", work])
    check("invalid reference path fails setup", rc == 2)
    alternate = work / "alternate-refs"; alternate.mkdir(exist_ok=True)
    for filename in ("mscorlib.dll", "System.dll", "System.Core.dll"):
        target = alternate / filename
        if not target.exists(): target.symlink_to(refs / filename)
    fakebin = work / "compiler-trace"; fakebin.mkdir(exist_ok=True)
    trace = work / "alternate-compiler-inputs.txt"
    wrapper = fakebin / "mcs"
    wrapper.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "' + str(trace.resolve()) + '"\nexec /usr/bin/mcs "$@"\n')
    wrapper.chmod(0o755)
    rc, _ = run("alternate-reference", ["env", "CODEC_REFERENCE_DIR="+str(alternate.resolve()),
                 "PATH="+str(fakebin.resolve())+":"+os.environ["PATH"], "sh", TESTS/"compile-negative"/"run.sh",
                 work/"object-overrides"/"probe.exe", work])
    arguments = trace.read_text().splitlines()
    check("alternate reference used by actual compile-shape invocations", rc == 0 and arguments.count("-r:"+str(alternate.resolve()/"mscorlib.dll")) == 15)
    rc, _ = run("term-ignoring", ["timeout", "-k", "1s", "1s", "sh", "-c", "trap '' TERM; while :; do sleep 1; done"])
    # subprocess reports a signal as -9; a shell reports the same event as 137.
    check("TERM-ignoring child killed", rc in (-9, 137))
    for status in (7, 124):
        rc, out = run("diagnostic-"+str(status), ["sh", "-c", "sh -c 'exit %d' || { rc=$?; tail -1 /dev/null; echo saved=$rc; exit $rc; }" % status])
        check("diagnostic retains status %d" % status, rc == status and "saved=%d" % status in out)
    print("repair controls checks=%d" % count)


if __name__ == "__main__":
    main()
