"""Assemble the two-architecture Mac service and Photoshop panel on Windows or macOS."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
import shutil
import struct
import subprocess
import tarfile
import zipfile

from PIL import Image
from assets import BUILD, HERE, LOCK, assets, digest

ROOT = HERE.parents[1]
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
NAME = "人物自动对齐本地服务"
APP = BUILD / "stage" / (NAME + ".app")
CONTENTS = APP / "Contents"
RES = CONTENTS / "Resources"
BIN = CONTENTS / "MacOS" / "PersonAlignService"
PANEL = "PersonAlignPS-" + VERSION
OUT = ROOT / "release" / "macOS"
BASE = OUT / f"PersonAlignPS-{VERSION}-macOS"
PLUGIN_FILES = ("manifest.json", "index.html", "index.js", "multi.js", "styles.css",
                "multi.css", "copyright.dat")
PY_FILES = ("service/server.py", "service/server_unified.py", "service/alignment.py",
            "service/protocol.py", "multiperson/engine.py", "multiperson/server_multi.py")


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def copy_text(src, dest):
    write(dest, src.read_bytes().replace(b"\r\n", b"\n"))


def path_in(root, name):
    member = PurePosixPath(name)
    if member.is_absolute() or ".." in member.parts or "\\" in name or ":" in name:
        raise ValueError(f"Unexpected archive path: {name}")
    return root.joinpath(*member.parts)


def runtime(archive, arch):
    prefix = RES / "runtime" / arch
    with tarfile.open(archive, "r:gz") as bundle:
        for entry in bundle:
            if not entry.isfile() or entry.name.endswith((".pyc", ".ps1")):
                continue
            name = entry.name.removeprefix("python/")
            if name.startswith("include/python3.12/"):
                output = path_in(BUILD / arch, name)
            elif name.startswith("lib/") and not name.startswith((
                "lib/python3.12/site-packages/", "lib/python3.12/ensurepip/",
                "lib/python3.12/config-", "lib/pkgconfig/",
            )):
                output = path_in(prefix, name)
            else:
                continue
            write(output, bundle.extractfile(entry).read())


def wheel(archive, targets):
    # Pure Python and universal2 libraries only need to be installed once.
    directory = "common" if len(targets) == 2 else targets[0]
    site = RES / "packages" / directory
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            if member.is_dir() or ".data/data/" in member.filename:
                continue
            if member.filename.endswith("/arm64.cpython-312-darwin.so") and member.file_size == 4152:
                # Unused x86-only placeholders inside MediaPipe's universal wheel.
                continue
            target = path_in(site, member.filename)
            if target.exists():
                raise ValueError(f"Wheel collision: {member.filename}")
            write(target, zf.read(member))


def compile_launcher():
    local = BUILD / "tools" / "ziglang" / ("zig.exe" if os.name == "nt" else "zig")
    zig = str(local) if local.is_file() else shutil.which("zig")
    if not zig:
        raise RuntimeError("Zig 0.14.1 required")
    env = {**os.environ, "ZIG_GLOBAL_CACHE_DIR": str(BUILD / "zig-cache"),
           "ZIG_LOCAL_CACHE_DIR": str(BUILD / "local-cache")}
    slices = []
    for arch in ("x86_64", "arm64"):
        target = "aarch64" if arch == "arm64" else arch
        prefix = RES / "runtime" / arch
        output = BUILD / arch / BIN.name
        subprocess.run([
            zig, "cc", "-target", f"{target}-macos.14.5", "-O2", "-Wall", "-Wextra",
            "-I", str(BUILD / arch / "include/python3.12"),
            str(HERE / "launcher.c"), "-L", str(prefix / "lib"), "-lpython3.12",
            f"-Wl,-rpath,@executable_path/../Resources/runtime/{arch}/lib",
            "-o", str(output),
        ], env=env, check=True)
        slices.append(output.read_bytes())
    # Fat Mach-O wraps complete thin binaries, including their original signatures.
    image = bytearray(struct.pack(">II", 0xCAFEBABE, len(slices)) + bytes(len(slices) * 20))
    for index, data in enumerate(slices):
        magic, cpu, subtype = struct.unpack_from("<III", data)
        if magic != 0xFEEDFACF or cpu != (0x1000007, 0x100000C)[index]:
            raise ValueError("Invalid launcher slice")
        image.extend(bytes((-len(image)) % 16384))
        struct.pack_into(">IIIII", image, 8 + 20*index, cpu, subtype, len(image), len(data), 14)
        image.extend(data)
    write(BIN, image)
    BIN.chmod(0o755)


def panel():
    directory = RES / PANEL
    for name in PLUGIN_FILES:
        src = ROOT / "plugin" / name
        if name == "copyright.dat":
            write(directory / name, src.read_bytes())
            continue
        content = src.read_text(encoding="utf-8")
        if name == "manifest.json":
            manifest = json.loads(content)
            if manifest["version"] != VERSION:
                raise ValueError("Panel version mismatch")
            manifest["host"]["minVersion"] = "24.4.0"
            content = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        elif name.endswith(".js"):
            if content.count('require("photoshop")') != 1:
                raise ValueError(f"Unexpected UXP imports: {name}")
            content = content.replace('require("photoshop")', 'require("./macos.js")')
            content = content.replace("启动服务.cmd", NAME)
        elif name == "index.html":
            content = content.replace(f"<strong>{VERSION}</strong>", f"<strong>{VERSION} · Mac</strong>")
        write(directory / name, content.encode())
    copy_text(HERE / "macos.js", directory / "macos.js")
    for script in directory.glob("*.js"):
        subprocess.run(["node", "--check", str(script)], check=True)
    with zipfile.ZipFile(str(BASE)+"-panel.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(directory.iterdir()):
            archive.write(file, f"{PANEL}/{file.name}")


def assemble():
    if APP.exists():
        if APP.resolve() != BUILD.resolve() / "stage" / (NAME + ".app"):
            raise RuntimeError("Unexpected staging location")
        shutil.rmtree(APP)
    RES.mkdir(parents=True)
    records = assets()
    for name, (path, targets) in records.items():
        if name.endswith(".tar.gz"):
            runtime(path, targets[0])
        elif name.endswith(".whl"):
            wheel(path, targets)
        elif name.endswith(".tflite"):
            write(RES / "packages/common/mediapipe/modules/pose_landmark" / name, path.read_bytes())
        elif name.endswith(".task"):
            write(RES / "multiperson/models" / name, path.read_bytes())
    for name in (*PY_FILES, "LICENSE", "THIRD_PARTY_NOTICES.md", "VERSION"):
        copy_text(ROOT / name, RES / name)
    copy_text(HERE / "mac_service.py", RES / "mac_service.py")
    copy_text(HERE / "使用说明.txt", RES / "使用说明.txt")
    copy_text(LOCK, RES / LOCK.name)
    icon = HERE.parent / "assets/person-align.png"
    with Image.open(icon) as image:
        image.save(RES / "PersonAlign.icns", format="ICNS")
    write(CONTENTS / "Info.plist", plistlib.dumps({
        "CFBundleIdentifier": "com.dq.person-align.service",
        "CFBundleVersion": VERSION, "CFBundleShortVersionString": VERSION,
        "CFBundleDevelopmentRegion": "zh_CN", "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleDisplayName": NAME, "CFBundleName": NAME, "CFBundleExecutable": BIN.name,
        "CFBundlePackageType": "APPL", "CFBundleIconFile": "PersonAlign.icns",
        "LSMinimumSystemVersion": "14.5", "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "Copyright © 2026 麦芽糖的羟基",
    }))
    panel()
    compile_launcher()


def package():
    from audit import audit
    audit()
    dest = str(BASE) + "-Universal.pkg"
    subprocess.run(["node", str(HERE / "pkg.mjs"), str(APP), dest], check=True)
    copy_text(HERE / "使用说明.txt", OUT / "使用说明.txt")
    source = str(BASE) + "-source.zip"
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
        paths = [*(ROOT / name for name in PY_FILES), *(ROOT / "plugin" / name for name in PLUGIN_FILES),
                 ROOT / "VERSION", ROOT / "LICENSE", ROOT / "THIRD_PARTY_NOTICES.md",
                 ROOT / "installer/assets/person-align.png", ROOT / "multiperson/single-baseline.json",
                 ROOT / ".gitattributes", ROOT / ".gitignore"]
        for folder in ("tests", "multiperson/tests"):
            paths.extend(p for p in (ROOT / folder).iterdir() if p.suffix in (".py", ".cjs"))
        paths.extend(p for p in HERE.iterdir() if p.suffix in (".py", ".c", ".js", ".mjs", ".md", ".json", ".txt"))
        paths.extend(HERE / "scripts" / name for name in ("preinstall", "postinstall"))
        archive.write(HERE / "README.md", f"{PANEL}-macOS/README.md")
        archive.write(HERE / "使用说明.txt", f"{PANEL}-macOS/使用说明.txt")
        for path in sorted(paths):
            if path.is_file() and not path.is_symlink():
                archive.write(path, f"{PANEL}-macOS/{path.relative_to(ROOT).as_posix()}")
    files = [Path(dest), Path(source), Path(str(BASE)+"-panel.zip"), OUT / "使用说明.txt"]
    write(OUT / "SHA256SUMS.txt", "".join(f"{digest(p)}  {p.name}\n" for p in files).encode())
    print(f"Built {dest}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", action="store_true")
    opts = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    assemble()
    if not opts.stage:
        package()
