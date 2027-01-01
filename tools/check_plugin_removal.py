"""Verify a build with no creator platform and a new, backend-only extension."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    tmp = root / "tmp"
    tmp.mkdir(exist_ok=True)
    pnpm = shutil.which("pnpm")
    if not pnpm:
        raise RuntimeError("pnpm required")
    with tempfile.TemporaryDirectory(prefix="package-check-", dir=tmp) as work:
        copy = Path(work)
        paths = subprocess.check_output([
            "git", "ls-files", "-z", "src", "frontend", "tests", "config", "remotion-studio",
            "pyproject.toml", "assets", "components",
        ], cwd=root).decode().split("\0")
        packages = Path("src/tuber_studio/plugins")
        for relative in paths:
            source = root / relative
            if not source.is_file() or Path(relative).is_relative_to(packages / "bilibili"):
                continue
            target = copy / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        shutil.copytree(root / "tests/fixtures/schema_probe", copy / packages / "schema_probe")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(copy / "src"), str(copy)]))
        for args in (["install", "--frozen-lockfile", "--ignore-scripts"], ["typecheck"], ["build"]):
            subprocess.run([pnpm, *args], cwd=copy / "frontend", env=env, check=True)
        subprocess.run([sys.executable, "-c", (
            "from pathlib import Path; import tuber_studio; "
            "assert Path(tuber_studio.__file__).resolve().is_relative_to(Path.cwd()); "
            "assert not Path('src/tuber_studio/plugins/bilibili').exists()"
        )], cwd=copy, env=env, check=True)
        subprocess.run([sys.executable, "-m", "pytest", "tests/browser/plugin_packages_acceptance.py",
                        "tests/browser/live_scene_title_acceptance.py",
                        "tests/browser/chat_execution_acceptance.py::test_real_chat_accepts_new_message_and_recovers_each_execution",
                        "-q", "--tb=short"], cwd=copy, env=env, check=True)


if __name__ == "__main__":
    main()
