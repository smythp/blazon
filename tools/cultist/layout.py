"""Pinned local build inputs; shared by the build and installer only."""
from pathlib import Path
import hashlib
import subprocess
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARCHIVE_SHA256 = "e538560be65739f562519ab518a75f9c65b3f57f87457403ae7cde683c12dab7"
LOADER_FILES = (
    ".doorstop_version", "libdoorstop.so", "run_bepinex.sh",
    *tuple("BepInEx/core/" + name + ".dll" for name in (
        "0Harmony", "0Harmony20", "BepInEx", "BepInEx.Harmony", "BepInEx.Preloader",
        "HarmonyXInterop", "Mono.Cecil", "Mono.Cecil.Mdb", "Mono.Cecil.Pdb",
        "Mono.Cecil.Rocks", "MonoMod.RuntimeDetour", "MonoMod.Utils")),
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def repos():
    local = ROOT / "repos"
    if local.is_dir():
        return local
    common = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True).strip()
    return Path(common).parent / "repos"


def default_archive():
    return repos() / "bepinex/BepInEx_linux_x64_5.4.23.5.zip"


def loader_payload(archive):
    data = Path(archive).read_bytes()
    if digest(data) != ARCHIVE_SHA256:
        raise ValueError("BepInEx archive SHA256 differs from pinned 5.4.23.5 package")
    with zipfile.ZipFile(archive) as package:
        return {name: package.read(name) for name in LOADER_FILES}
