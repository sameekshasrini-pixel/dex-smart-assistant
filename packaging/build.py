"""Build helper for packaging DEX with PyInstaller on Windows and macOS."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SPEC_PATH = Path(__file__).resolve().parent / "dex.spec"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Package DEX into a Windows EXE or macOS .app bundle.")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="Build a single-file Windows executable (ignored on macOS .app bundles).",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Clean PyInstaller cache and remove temporary build artifacts before building.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run '--check' against the packaged executable after building.",
    )
    return parser.parse_args(argv)


def built_executable_path(dist_dir: Path, onefile: bool = False) -> Path:
    if sys.platform == "darwin":
        return dist_dir / "DEX.app" / "Contents" / "MacOS" / "DEX"
    if sys.platform == "win32":
        return dist_dir / ("DEX.exe" if onefile else "DEX/DEX.exe")
    return dist_dir / ("DEX" if onefile else "DEX/DEX")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        import PyInstaller  # noqa: F401  # type: ignore[import-not-found]
    except ImportError:
        print(
            "PyInstaller is not installed in the active Python environment.\n"
            "Install it with: pip install pyinstaller",
            file=sys.stderr,
        )
        return 1

    env = os.environ.copy()
    if args.onefile:
        env["DEX_ONEFILE"] = "1"
    else:
        env.pop("DEX_ONEFILE", None)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--distpath",
        str(ROOT_DIR / "dist"),
        "--workpath",
        str(ROOT_DIR / "build"),
    ]
    if args.clean:
        cmd.append("--clean")
    cmd.append(str(SPEC_PATH))

    proc = subprocess.run(cmd, cwd=str(ROOT_DIR), env=env, check=False)
    if proc.returncode != 0:
        return proc.returncode

    exe_path = built_executable_path(ROOT_DIR / "dist", onefile=args.onefile)
    print(f"Packaged DEX output: {exe_path}")
    if args.check and exe_path.exists():
        check_proc = subprocess.run([str(exe_path), "--check"], check=False)
        return check_proc.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
