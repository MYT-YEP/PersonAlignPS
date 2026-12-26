"""Fetch locked, binary-only macOS dependencies without installing them on the builder."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlparse

from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import parse_wheel_filename

HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / "build" / "macos"
CACHE = BUILD / "downloads"
LOCK = HERE / "assets.lock.json"
ARCHS = ("arm64", "x86_64")
PYTHON = "3.12.16"
RELEASE = "20261215"
RUNTIME = {
    "aarch64": "608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255",
    "x86_64": "c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995",
}
MODELS = {
    "https://storage.googleapis.com/mediapipe-assets/pose_landmark_heavy.tflite":
        "59e42d71bcd44cbdbabc419f0ff76686595fd265419566bd4009ef703ea8e1fe",
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_full/float16/1/pose_landmarker_full.task":
        "5134a3aad27a58b93da0088d431f366da362b44e3ccfbe3462b3827a839011b1",
}
# Only the imports used by the vision service and its macOS window are shipped.
WHEELS = {
    "mediapipe": "0.10.21", "numpy": "1.26.4", "opencv-contrib-python": "4.11.0.86",
    "protobuf": "4.25.9", "absl-py": "2.3.1", "attrs": "25.4.0", "flatbuffers": "25.12.19",
    "matplotlib": "3.10.8", "contourpy": "1.3.3", "cycler": "0.12.1",
    "fonttools": "4.61.1", "kiwisolver": "1.4.9", "packaging": "25.0",
    "pillow": "12.2.0", "pyparsing": "3.3.2", "python-dateutil": "2.9.0.post0", "six": "1.17.0",
    "pyobjc-core": "11.1", "pyobjc-framework-Cocoa": "11.1",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, target):
    subprocess.run(["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                    "--retry", "3", "--connect-timeout", "20", "--max-time", "420",
                    "-o", str(target), url], check=True)


def choose_wheels(name, version):
    meta = CACHE / f"{name}-{version}.json"
    if not meta.exists():
        download(f"https://pypi.org/pypi/{name}/{version}/json", meta)
    candidates = {}
    for info in json.loads(meta.read_bytes())["urls"]:
        if info["yanked"] or not info["filename"].endswith(".whl"):
            continue
        for tag in parse_wheel_filename(info["filename"])[3]:
            candidates[tag] = info
    chosen = {}
    for arch in ARCHS:
        mac = list(mac_platforms((13, 0), arch))
        tags = list(cpython_tags((3, 12), abis=["cp312"], platforms=mac))
        tags.extend(compatible_tags((3, 12), "cp312", mac))
        matches = [candidates[tag] for tag in tags if tag in candidates]
        if not matches:
            raise ValueError(f"No macOS 13 wheel for {name} {version} {arch}")
        info = next((f for f in matches if "universal2" in f["filename"]), matches[0])
        if urlparse(info["url"]).hostname != "files.pythonhosted.org":
            raise ValueError(info["url"])
        chosen.setdefault(info["url"], {"sha256": info["digests"]["sha256"], "arch": []})["arch"].append(arch)
    return chosen


def refresh_lock():
    records = {url: {"sha256": sha, "arch": list(ARCHS)} for url, sha in MODELS.items()}
    for target, sha in RUNTIME.items():
        url = (f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE}/"
               f"cpython-{PYTHON}%2B{RELEASE}-{target}-apple-darwin-install_only_stripped.tar.gz")
        records[url] = {"sha256": sha, "arch": ["arm64" if target == "aarch64" else target]}
    for name, version in WHEELS.items():
        print(f"Resolving {name} {version}", flush=True)
        records.update(choose_wheels(name, version))
    LOCK.write_text(json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def assets(offline=True):
    result = {}
    for url, info in json.loads(LOCK.read_bytes()).items():
        name = unquote(urlparse(url).path.split("/")[-1])
        if Path(name).name != name or name in ("", ".", "..") or name in result:
            raise ValueError(name)
        path = CACHE / name
        if not path.exists() and not offline:
            print(f"Fetching {name}", flush=True)
            tmp = path.with_suffix(".part")
            download(url, tmp)
            if digest(tmp) != info["sha256"]:
                raise ValueError(f"Checksum mismatch for {name}")
            tmp.replace(path)
        if not path.is_file() or digest(path) != info["sha256"]:
            raise ValueError(f"Missing or corrupt asset: {path}")
        result[name] = (path, info["arch"])
    return result


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--refresh", action="store_true", help="Resolve a new lock from the pinned versions")
    args.add_argument("--offline", action="store_true")
    options = args.parse_args()
    CACHE.mkdir(exist_ok=True, parents=True)
    if options.refresh:
        refresh_lock()
    print(f"{len(assets(options.offline))} verified archives and models")
