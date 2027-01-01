"""Verify the installed application contains this checkout's extensions and UI."""

import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile


def main():
    root = Path(__file__).resolve().parents[2]
    package = root / "src/tuber_studio"
    web = package / "web_dist"
    required = {web / "index.html", web / "live.html", web / "overlay.html"}
    required.update(p for p in web.rglob("*") if p.is_file())
    for manifest in (package / "plugins").glob("*/manifest.json"):
        required.update((manifest, manifest.parent / "backend/__init__.py"))
    tmp = root / "tmp"
    tmp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="wheel-") as work:
        subprocess.run(["uv", "build", "--wheel", "--out-dir", work], cwd=root, check=True)
        wheel, = Path(work).glob("*.whl")
        with ZipFile(wheel) as archive:
            for path in sorted(required):
                key = path.relative_to(package.parent).as_posix()
                if not path.is_file() or key not in archive.namelist() or archive.read(key) != path.read_bytes():
                    raise ValueError(f"Wheel is missing or out of date: {key}")
    print(f"Verified {len(required)} plugin entry and workbench files")


if __name__ == "__main__":
    main()
