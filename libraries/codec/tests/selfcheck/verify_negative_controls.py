"""Negative controls for verify-source-inclusion.py: on disposable copies of
the codec tree, a missing, duplicated, stale or extra source and a bad staged
set must each FAIL the check; the untouched copy must pass. Runnable now.

    python3 -B verify_negative_controls.py WORKDIR
"""
import importlib.util
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODEC = os.path.abspath(os.path.join(HERE, "..", ".."))


def load(copy):
    spec = importlib.util.spec_from_file_location("vsi", os.path.join(copy, "tests", "verify-source-inclusion.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fresh(work, name):
    copy = os.path.join(work, "vsi-" + name)
    if os.path.exists(copy):
        shutil.rmtree(copy)
    os.makedirs(os.path.join(copy, "tests", "harness"))
    shutil.copytree(os.path.join(CODEC, "src"), os.path.join(copy, "src"))
    for f in ("sources.txt", "Blazon.Source.Codec.csproj"):
        shutil.copy(os.path.join(CODEC, f), os.path.join(copy, f))
    shutil.copy(os.path.join(CODEC, "tests", "verify-source-inclusion.py"), os.path.join(copy, "tests"))
    shutil.copy(os.path.join(CODEC, "tests", "harness", "Conformance.Net8.csproj"), os.path.join(copy, "tests", "harness"))
    shutil.copy(os.path.join(CODEC, "tests", "harness", "Conformance.cs"), os.path.join(copy, "tests", "harness"))
    return copy


def run(copy, extra=()):
    mod = load(copy)
    out = []
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            rc = mod.main(["x"] + list(extra))
        except SystemExit as e:
            rc = 1
            buf.write(str(e) + "\n")
    return rc, buf.getvalue()


def main(argv):
    work = argv[1]
    checks, fired = 0, 0

    def expect(name, rc, want, output, reason=None):
        nonlocal checks, fired
        checks += 1
        ok = (rc == 0) == want and (reason is None or reason in output)
        fired += ok
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else "\n" + output))

    copy = fresh(work, "positive")
    rc, out = run(copy)
    expect("untouched copy passes", rc, True, out)

    copy = fresh(work, "missing")
    os.remove(os.path.join(copy, "src", "JsonCodec.cs"))
    rc, out = run(copy)
    expect("missing canonical file fails", rc, False, out)

    copy = fresh(work, "missing-from-project")
    p = os.path.join(copy, "Blazon.Source.Codec.csproj")
    t = open(p).read().replace('<Compile Include="src/JsonCodec.cs" />', "")
    open(p, "w").write(t)
    rc, out = run(copy)
    expect("manifest file absent from project fails", rc, False, out)

    copy = fresh(work, "duplicate")
    p = os.path.join(copy, "tests", "harness", "Conformance.Net8.csproj")
    t = open(p).read().replace('<Compile Include="../../src/JsonCodec.cs" Link="src/JsonCodec.cs" />',
                               '<Compile Include="../../src/JsonCodec.cs" Link="src/JsonCodec.cs" />\n    <Compile Include="../../src/JsonCodec.cs" Link="src/JsonCodec2.cs" />')
    open(p, "w").write(t)
    rc, out = run(copy)
    expect("duplicated Compile item fails", rc, False, out)

    copy = fresh(work, "stale")
    os.makedirs(os.path.join(copy, "tests", "harness", "staged"))
    staged = os.path.join(copy, "tests", "harness", "staged", "JsonCodec.cs")
    open(staged, "w").write(open(os.path.join(copy, "src", "JsonCodec.cs")).read() + "\n// drift\n")
    p = os.path.join(copy, "tests", "harness", "Conformance.Net8.csproj")
    t = open(p).read().replace('Include="../../src/JsonCodec.cs"', 'Include="staged/JsonCodec.cs"')
    open(p, "w").write(t)
    rc, out = run(copy)
    expect("stale (hash-differing) linked copy fails", rc, False, out)

    copy = fresh(work, "extra")
    open(os.path.join(copy, "src", "Extra.cs"), "w").write("// not in manifest\n")
    rc, out = run(copy)
    expect("extra canonical file not in manifest fails", rc, False, out)

    copy = fresh(work, "extra-compile")
    open(os.path.join(copy, "tests", "harness", "Helper.cs"), "w").write("// not allowlisted\n")
    p = os.path.join(copy, "tests", "harness", "Conformance.Net8.csproj")
    t = open(p).read().replace('<Compile Include="Conformance.cs" />', '<Compile Include="Conformance.cs" />\n    <Compile Include="Helper.cs" />')
    open(p, "w").write(t)
    rc, out = run(copy)
    expect("extra non-allowlisted Compile item fails", rc, False, out)

    copy = fresh(work, "unsorted")
    p = os.path.join(copy, "sources.txt")
    lines = open(p).read().splitlines()
    open(p, "w").write("\n".join(reversed(lines)) + "\n")
    rc, out = run(copy)
    expect("unsorted manifest fails", rc, False, out)

    copy = fresh(work, "staged-good")
    staged_dir = os.path.join(work, "staged-good-dir")
    if os.path.exists(staged_dir):
        shutil.rmtree(staged_dir)
    shutil.copytree(os.path.join(copy, "src"), staged_dir)
    rc, out = run(copy, ["--staged", staged_dir])
    expect("faithful staged copy passes", rc, True, out)
    with open(os.path.join(staged_dir, "JsonValue.cs"), "a") as fh:
        fh.write("// drift\n")
    rc, out = run(copy, ["--staged", staged_dir])
    expect("drifted staged copy fails", rc, False, out)
    os.remove(os.path.join(staged_dir, "JsonMember.cs"))
    rc, out = run(copy, ["--staged", staged_dir])
    expect("incomplete staged copy fails", rc, False, out)

    for variant in ("import", "glob", "condition"):
        copy = fresh(work, variant)
        project = os.path.join(copy, "tests", "harness", "Conformance.Net8.csproj")
        text = open(project).read()
        if variant == "condition":
            text = text.replace('Include="../../src/JsonCodec.cs"', 'Condition="false" Include="../../src/JsonCodec.cs"')
        else:
            open(os.path.join(copy, "tests", "harness", "Injected.cs"), "w").write("// extra")
            if variant == "glob":
                text = text.replace("<EnableDefaultCompileItems>false", "<EnableDefaultCompileItems>true").replace("<EnableDefaultItems>false", "<EnableDefaultItems>true")
            else:
                open(os.path.join(copy, "tests", "harness", "Injected.targets"), "w").write('<Project><ItemGroup><Compile Include="Injected.cs" /></ItemGroup></Project>')
                text = text.replace("</Project>", '<Import Project="Injected.targets" /></Project>')
        open(project, "w").write(text)
        rc, out = run(copy)
        expect("evaluated " + variant + " fails", rc, False, out)

    for name, relative in (("library", "Blazon.Source.Codec.csproj"),
                           ("harness", "tests/harness/Conformance.Net8.csproj")):
        copy = fresh(work, "release-" + name)
        project = os.path.join(copy, relative)
        with open(os.path.join(os.path.dirname(project), "Injected.cs"), "w") as fh:
            fh.write("internal static class ReleaseOnlyExtraSource { }\n")
        with open(project) as fh:
            text = fh.read()
        item = '<ItemGroup><Compile Include="Injected.cs" Condition="\'$(Configuration)\' == \'Release\'" /></ItemGroup>'
        with open(project, "w") as fh:
            fh.write(text.replace("</Project>", item + "\n</Project>"))
        rc, out = run(copy)
        expect("Release-only extra in " + name + " fails", rc, False, out,
               "extra library file not in manifest:")

    print("verify negative controls checks=%d fired=%d" % (checks, fired))
    return 0 if checks == fired and checks > 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
