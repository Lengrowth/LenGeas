"""Strict Python and TypeScript type checks."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    result = subprocess.run(
        [
            "uv",
            "run",
            "--frozen",
            "mypy",
            "--strict",
            "apps/api",
            "apps/workers",
            "packages/runtime",
            "packages/domain",
            "packages/persistence",
            "packages/simulation",
            "packages/schemas",
            "tools",
        ],
        cwd=ROOT,
        check=False,
    )
    if result.returncode:
        return result.returncode
    # The Python SDK lives below packages/sdk-python, whose directory name is
    # not a valid Python package identifier for mypy. A temporary mirror lets
    # the strict check run without renaming the documented package directory.
    sdk_source = ROOT / "packages" / "sdk-python" / "lengeas_sdk"
    if sdk_source.exists():
        with tempfile.TemporaryDirectory(prefix="lengeas-sdk-mypy-") as temp_dir:
            mirror = Path(temp_dir) / "lengeas_sdk"
            shutil.copytree(
                sdk_source,
                mirror,
                ignore=shutil.ignore_patterns("__pycache__"),
                dirs_exist_ok=True,
            )
            result = subprocess.run(
                ["uv", "run", "--frozen", "mypy", "--strict", str(mirror)],
                cwd=ROOT,
                check=False,
            )
            if result.returncode:
                return result.returncode
    # The generated model lives below packages/sdk-python, whose directory name
    # is not a valid Python package identifier for mypy. compileall below checks
    # its syntax while the repository mypy pass checks all importable packages.
    result = subprocess.run(
        [
            "uv",
            "run",
            "--frozen",
            "python",
            "-m",
            "compileall",
            "-q",
            "apps",
            "packages",
            "tools",
            "tests",
        ],
        cwd=ROOT,
        check=False,
    )
    if result.returncode:
        return result.returncode
    node = "pnpm.cmd" if sys.platform == "win32" else "pnpm"
    result = subprocess.run(
        [node, "exec", "tsc", "--noEmit", "--project", "tsconfig.json"], cwd=ROOT, check=False
    )
    if result.returncode:
        return result.returncode
    result = subprocess.run(
        ["node", "--experimental-strip-types", "tests/unit/definitions/typescript_validator.mts"],
        cwd=ROOT,
        check=False,
    )
    if result.returncode:
        return result.returncode
    print("PASS typecheck: strict Python and TypeScript")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
