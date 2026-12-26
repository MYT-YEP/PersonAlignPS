"""Run the shipped Bash functions on a disposable Photoshop directory with mock Mac utilities."""
from pathlib import Path
import shutil
import subprocess
import tempfile

from build import HERE, BUILD, PANEL, RES


def test():
    script = (HERE / "scripts/postinstall").read_text(encoding="utf-8")
    bash = shutil.which("bash")
    for name in ("preinstall", "postinstall"):
        subprocess.run([bash, "-n", str(HERE / "scripts" / name)], check=True)
    functions = script[script.index("install_panel()"):script.index("installed=0")]
    functions = functions.replace("/usr/bin/ditto", "copy_panel").replace("/usr/bin/plutil", "read_id")
    harness = """
set -eu
export PATH=/usr/bin:/bin:$PATH
panel=PersonAlignPS-2.0.0
source_dir="$PWD/panel"
copy_panel() { cp -R "$1" "$2"; }
read_id() { if grep -q com.dq.person-align "$6"; then echo com.dq.person-align; else echo unrelated; fi; }
""" + functions + """
for v in 24.4 24.4.0 24.7.2 24.10 25.1 26.0.0 27.1; do supported_version "$v" || exit 1; done
for v in 23.9 24 24.0 24.3.9 28.0 invalid; do if supported_version "$v"; then exit 1; fi; done
directory="$PWD/Adobe Photoshop 2026"
dest="$directory/Plug-ins/$panel"
mkdir -p "$directory"
install_panel "$directory"
diff -qr "$source_dir" "$dest"
install_panel "$directory"
test -z "$(/usr/bin/find "$directory" -name '.personalign.*')"
touch "$dest/user-copy"
install_panel "$directory"
test ! -f "$dest/user-copy"
test -f "$directory"/.personalign.*/~previous/user-copy
mv "$dest/manifest.json" "$dest/old.json"
touch "$dest/manifest.json"
if install_panel "$directory"; then exit 1; fi
test -f "$dest/old.json"
"""
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        shutil.copytree(RES / PANEL, Path(tmp) / "panel")
        subprocess.run([bash, "--noprofile", "--norc", "-s"], input=harness.encode(), cwd=tmp, check=True)
    print("PASS: Bash syntax, version range, initial install, repeat install, backup and ID conflict")


if __name__ == "__main__":
    test()
