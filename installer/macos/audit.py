"""Static audit of both architectures and their non-system dynamic libraries."""
from __future__ import annotations

from pathlib import Path
import plistlib
import sys
from assets import ARCHS, BUILD
from build import BIN, CONTENTS, RES, VERSION

sys.path.insert(0, str(BUILD / "tools"))
from macholib.MachO import MachO

CPU = {0x100000C: "arm64", 0x1000007: "x86_64"}


def audit():
    plist = plistlib.loads((CONTENTS / "Info.plist").read_bytes())
    assert plist["CFBundleExecutable"] == BIN.name and plist["CFBundleVersion"] == VERSION
    counts = dict.fromkeys(ARCHS, 0)
    minimum = dict.fromkeys(ARCHS, 0)
    problems = []
    files = [BIN, *RES.rglob("*.dylib"), *RES.rglob("*.so")]
    for file in files:
        short = file.relative_to(CONTENTS).as_posix()
        expected = {arch for arch in ARCHS if f"/{arch}/" in short} or set(ARCHS)
        found = set()
        for header in MachO(str(file)).headers:
            arch = CPU[header.header.cputype]
            found.add(arch)
            counts[arch] += 1
            names = [cmd.get_cmd_name() for cmd, _, _ in header.commands]
            if arch == "arm64" and "LC_CODE_SIGNATURE" not in names:
                problems.append(f"{short} no ARM code signature")
            for command, detail, data in header.commands:
                kind = command.get_cmd_name()
                if kind in ("LC_BUILD_VERSION", "LC_VERSION_MIN_MACOSX"):
                    target = detail.minos if kind == "LC_BUILD_VERSION" else detail.version
                    minimum[arch] = max(minimum[arch], target)
                    if target > (14 << 16 | 5 << 8):
                        problems.append(f"{short} needs {target:#x}")
                if kind not in ("LC_LOAD_DYLIB", "LC_REEXPORT_DYLIB"):
                    continue
                dependency = data.rstrip(b"\0").decode()
                if dependency.startswith(("/usr/lib/", "/System/Library/")):
                    continue
                resolved = Path(dependency.replace("@loader_path", str(file.parent))
                               .replace("@executable_path", str(BIN.parent))
                               .replace("@rpath", str(RES / "runtime" / arch / "lib")))
                if not resolved.is_file() or not resolved.resolve().is_relative_to(CONTENTS):
                    problems.append(f"{short} [{arch}] unresolved {dependency}")
            if file == BIN:
                expected_rpath = f"@executable_path/../Resources/runtime/{arch}/lib".encode()
                rpaths = [data.rstrip(b"\0") for cmd, _, data in header.commands if cmd.get_cmd_name() == "LC_RPATH"]
                assert rpaths == [expected_rpath], rpaths
        if not found.issuperset(expected):
            problems.append(f"{short} needs {expected}, found {found}")
    print("Mach-O slices", counts, "minimum OS", {a: hex(v) for a, v in minimum.items()})
    if problems:
        raise SystemExit("\n".join(problems))


if __name__ == "__main__":
    audit()
