"""Check library dependencies offline with a fresh cache.

Asserts the evaluated net48 library settings (TargetFramework, LangVersion,
NoStdLib, DisableImplicitFrameworkReferences, AutomaticallyUseReferenceAssemblyPackages,
FrameworkPathOverride), that no PackageReference exists in either project
text, that the resolved assets of a fresh isolated restore contain no external
package, that the reference mscorlib exists and its hash is recorded, and that
the built library's only assembly reference is mscorlib 4.0.0.0 (monodis).

    python3 -B libraries/codec/tests/verify-dependencies.py --dll BUILT.dll --work DIR [--reference-dir /usr/lib/mono/4.8-api]
"""
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODEC = os.path.abspath(os.path.join(HERE, ".."))
LIB = os.path.join(CODEC, "Blazon.Source.Codec.csproj")
NET8 = os.path.join(HERE, "harness", "Conformance.Net8.csproj")


def run(cmd, env, cwd=None, timeout=300):
    p = subprocess.run(["timeout", "-k", "5s", str(timeout) + "s"] + cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout+10)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def main(argv):
    args = dict(zip(argv[1::2], argv[2::2]))
    dll = args.get("--dll")
    work = args.get("--work")
    refdir = args.get("--reference-dir", "/usr/lib/mono/4.8-api")
    if not dll or not work:
        raise SystemExit("usage: --dll BUILT.dll --work DIR [--reference-dir DIR]")
    problems = []
    ref = os.path.join(refdir, "mscorlib.dll")
    if not os.path.exists(ref):
        print("dependency check setup failure: reference mscorlib missing at " + ref)
        return 2
    ref_hash = hashlib.sha256(open(ref, "rb").read()).hexdigest()
    for project in (LIB, NET8):
        text = open(project, encoding="utf-8").read()
        if re.search(r"<PackageReference", text):
            problems.append("PackageReference present in " + os.path.basename(project))
    lib_text = open(LIB, encoding="utf-8").read()
    for prop, value in (("TargetFramework", "net48"), ("LangVersion", "7.0"), ("NoStdLib", "true"),
                        ("DisableImplicitFrameworkReferences", "true"), ("AutomaticallyUseReferenceAssemblyPackages", "false")):
        if "<%s>%s</%s>" % (prop, value, prop) not in lib_text:
            problems.append("library project lacks <%s>%s</%s>" % (prop, value, prop))
    if "<LangVersion>7.0</LangVersion>" not in open(NET8, encoding="utf-8").read():
        problems.append("net8 harness LangVersion not pinned to 7.0")
    env = dict(os.environ)
    env.update({
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
        "NUGET_PACKAGES": os.path.join(work, "nuget-packages"), "NUGET_HTTP_CACHE_PATH": os.path.join(work, "nuget-http"),
        "NUGET_PLUGINS_CACHE_PATH": os.path.join(work, "nuget-plugins"), "DOTNET_CLI_HOME": os.path.join(work, "dotnet-home"),
        "MSBUILDDISABLENODEREUSE": "1",
    })
    offline_cfg = os.path.join(work, "nuget.config")
    with open(offline_cfg, "w") as fh:
        fh.write('<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>')
    out_dir = os.path.join(work, "lib-eval")
    ext = out_dir + "/obj/"
    code, out = run(["dotnet", "restore", LIB, "--configfile", offline_cfg, "--packages", env["NUGET_PACKAGES"],
                     "-p:CodecReferenceDirectory=" + refdir, "-p:MSBuildProjectExtensionsPath=" + ext,
                     "-p:BaseIntermediateOutputPath=" + ext, "-nologo", "-v:q"], env)
    if code != 0:
        print("dependency check setup failure: isolated offline restore failed\n" + out)
        return 2
    code, out = run(["dotnet", "msbuild", LIB, "-nologo", "-v:q", "-p:Configuration=Release",
                     "-p:MSBuildProjectExtensionsPath=" + ext, "-p:BaseIntermediateOutputPath=" + ext,
                     "-p:CodecReferenceDirectory=" + refdir, "-p:RestoreConfigFile=" + offline_cfg,
                     "-p:OutputPath=" + out_dir + "/bin/", "-getProperty:TargetFramework", "-getProperty:LangVersion",
                     "-getProperty:NoStdLib", "-getProperty:DisableImplicitFrameworkReferences",
                     "-getProperty:AutomaticallyUseReferenceAssemblyPackages", "-getProperty:FrameworkPathOverride",
                     "-getItem:PackageReference", "-getItem:Reference"], env)
    if code != 0:
        print("dependency check setup failure: msbuild evaluation failed\n" + out)
        return 2
    try:
        evaluated = json.loads(out[out.index("{"):])
    except ValueError:
        print("dependency check setup failure: unparseable msbuild output\n" + out)
        return 2
    props = evaluated.get("Properties", {})
    for prop, value in (("TargetFramework", "net48"), ("LangVersion", "7.0"), ("NoStdLib", "true"),
                        ("DisableImplicitFrameworkReferences", "true"), ("AutomaticallyUseReferenceAssemblyPackages", "false"),
                        ("FrameworkPathOverride", refdir)):
        if props.get(prop) != value:
            problems.append("evaluated %s=%r, expected %r" % (prop, props.get(prop), value))
    items = evaluated.get("Items", {})
    if items.get("PackageReference"):
        problems.append("evaluated PackageReference items: %r" % items["PackageReference"])
    refs = [r.get("Identity") for r in items.get("Reference", [])]
    if refs != ["mscorlib"]:
        problems.append("evaluated Reference items %r, expected only mscorlib" % refs)
    assets = os.path.join(out_dir, "obj", "project.assets.json")
    if not os.path.exists(assets):
        found = []
        for root, _dirs, files in os.walk(out_dir):
            if "project.assets.json" in files:
                found.append(os.path.join(root, "project.assets.json"))
        if len(found) == 1:
            assets = found[0]
    if not os.path.exists(assets):
        problems.append("no project.assets.json produced by isolated restore under " + out_dir)
    else:
        a = json.load(open(assets))
        libs = a.get("libraries", {})
        if libs:
            problems.append("resolved assets contain packages: %s" % sorted(libs))
        if os.path.isdir(env["NUGET_PACKAGES"]) and os.listdir(env["NUGET_PACKAGES"]):
            problems.append("isolated package cache is not empty: %s" % os.listdir(env["NUGET_PACKAGES"]))
    if not os.path.exists(dll):
        print("dependency check setup failure: built library missing " + dll)
        return 2
    code, out = run(["monodis", "--assemblyref", dll], env)
    if code != 0:
        print("dependency check setup failure: monodis failed\n" + out)
        return 2
    names = re.findall(r"Name=(\S+)", out)
    versions = re.findall(r"Version=(\S+)", out)
    if names != ["mscorlib"] or versions != ["4.0.0.0"]:
        problems.append("assembly references %r %r, expected only mscorlib 4.0.0.0" % (names, versions))
    code, build_out = run(["dotnet", "build", LIB, "--no-restore", "-c", "Release", "-nologo", "-v:q",
                           "-p:CodecReferenceDirectory=" + refdir, "-p:MSBuildProjectExtensionsPath=" + ext,
                           "-p:BaseIntermediateOutputPath=" + ext, "-p:OutputPath=" + out_dir + "/bin/"], env)
    if code != 0:
        print("canonical SDK build failure exit=%d\n%s" % (code, build_out))
        return 2
    sdk_dll = os.path.join(out_dir, "bin", "Blazon.Source.Codec.dll")
    sdk_code, sdk_refs = run(["monodis", "--assemblyref", sdk_dll], env)
    if sdk_code or re.findall(r"Name=(\S+)", sdk_refs) != ["mscorlib"] or re.findall(r"Version=(\S+)", sdk_refs) != ["4.0.0.0"]:
        problems.append("canonical SDK assembly references differ: " + sdk_refs)
    print("canonical SDK build: " + sdk_dll + " sha256=" + hashlib.sha256(open(sdk_dll, "rb").read()).hexdigest())
    record = {"verifier_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest(),
              "reference_mscorlib": ref, "reference_sha256": ref_hash, "assembly_refs": names,
              "evaluated": props, "dll": dll, "dll_sha256": hashlib.sha256(open(dll, "rb").read()).hexdigest()}
    print(json.dumps(record, indent=1, sort_keys=True))
    if problems:
        for p in problems:
            print("dependency check failed: " + p)
        return 1
    print("dependency check ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
