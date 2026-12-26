"""Read back the delivered installer, including every archived file and mode."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import PurePosixPath
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib

from assets import digest, HERE
from build import APP, BASE, OUT, PANEL, PY_FILES, RES, ROOT


def read_xar(stream):
    magic, header_length, version, length, unpacked, algorithm = struct.unpack(">4sHHQQI", stream.read(28))
    assert (magic, header_length, version, algorithm) == (b"xar!", 28, 1, 1)
    toc = stream.read(length)
    heap = stream.tell()
    assert hashlib.sha1(toc).digest() == stream.read(20)
    xml = zlib.decompress(toc)
    assert len(xml) == unpacked
    for entry in ET.fromstring(xml).findall(".//file"):
        data = entry.find("data")
        if data is None:
            continue
        stream.seek(heap + int(data.findtext("offset")))
        raw = stream.read(int(data.findtext("length")))
        assert hashlib.sha1(raw).hexdigest() == data.findtext("archived-checksum")
        if data.find("encoding").get("style") == "application/x-gzip":
            raw = zlib.decompress(raw)
        assert hashlib.sha1(raw).hexdigest() == data.findtext("extracted-checksum")
        assert len(raw) == int(data.findtext("size"))
        yield entry.findtext("name"), raw


def check_cpio(data, scripts):
    names = set()
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        while True:
            header = stream.read(76)
            assert header[:6] == b"070707"
            mode = int(header[18:24], 8)
            name = stream.read(int(header[59:65], 8))[:-1].decode()
            if name == "TRAILER!!!":
                assert not stream.read().strip(b"\0")
                break
            relative = PurePosixPath(name)
            assert not relative.is_absolute() and ".." not in relative.parts
            assert name not in names and "\\" not in name
            names.add(name)
            source = (HERE / "scripts" if scripts else APP.parent) / relative
            size = int(header[65:76], 8)
            if stat.S_ISDIR(mode):
                assert size == 0 and source.is_dir()
                continue
            assert stat.S_ISREG(mode) and source.is_file(), name
            assert int(header[24:30], 8) == 0
            assert not name.endswith((".key", ".ps1", ".exe", ".pem", ".pyc", ".log"))
            assert mode & 0o777 == (0o755 if scripts or name.endswith(("/PersonAlignService", ".so", ".dylib")) else 0o644)
            assert hashlib.sha256(stream.read(size)).hexdigest() == digest(source), name
    return names


def verify():
    with open(str(BASE) + "-Universal.pkg", "rb") as pkg:
        found = set()
        for name, data in read_xar(pkg):
            found.add(name)
            if name == "PackageInfo":
                info = ET.fromstring(data)
                assert info.get("install-location") == "/Applications"
                assert info.find("bundle").get("path") == "./" + APP.name
                assert {item.get("file") for item in info.find("scripts")} == {"./preinstall", "./postinstall"}
                count = int(info.find("payload").get("numberOfFiles"))
            elif name == "Distribution":
                doc = ET.fromstring(data)
                assert set(doc.find("options").get("hostArchitectures").split(",")) == {"x86_64", "arm64"}
                assert doc.find(".//os-version").get("min") == "14.5"
            elif name == "Scripts":
                assert check_cpio(data, True) == {".", "./preinstall", "./postinstall"}
            elif name == "Payload":
                entries = check_cpio(data, False)
            elif name == "Bom":
                assert data.startswith(b"BOMStore")
    assert found == {"Distribution", "Scripts", "PackageInfo", "Payload", "Bom", "welcome.html", "conclusion.html"}
    assert len(entries) == count + 1
    assert entries == {".", "./" + APP.name} | {"./" + file.relative_to(APP.parent).as_posix() for file in APP.rglob("*")}
    with zipfile.ZipFile(str(BASE) + "-panel.zip") as panel:
        manifest = json.loads(panel.read(f"{PANEL}/manifest.json"))
        assert manifest["host"]["minVersion"] == "24.4.0"
        for filename in panel.namelist():
            assert panel.read(filename) == (RES / filename).read_bytes()
        assert panel.read(f"{PANEL}/copyright.dat") == (ROOT / "plugin/copyright.dat").read_bytes()
    with zipfile.ZipFile(str(BASE) + "-source.zip") as source:
        assert source.testzip() is None
        assert not any(file.endswith((".key", ".pem", ".log", ".pfx", ".p12")) for file in source.namelist())
        for file in PY_FILES:
            assert source.read(f"{PANEL}-macOS/{file}").replace(b"\r\n", b"\n") == (RES / file).read_bytes()
    for line in (OUT / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        sha, name = line.split("  ", 1)
        assert sha == digest(OUT / name)
    print(f"PASS: {count} PKG entries, install scripts, panel, source and release checksums")


if __name__ == "__main__":
    verify()
