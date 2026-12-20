"""SDK conformance CLI: serve the scripted testing API and run language runners."""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import importlib.util  # noqa: E402

_MODULE_PATH = ROOT / "tests" / "contract" / "sdk-conformance" / "sdk_conformance_api.py"


def _load_conformance_module() -> Any:
    spec = importlib.util.spec_from_file_location("sdk_conformance_api", _MODULE_PATH)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load conformance module: {_MODULE_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_conformance = _load_conformance_module()
RUNNERS_DIR = ROOT / "tests" / "contract" / "sdk-conformance" / "runners"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def serve(port: int) -> None:
    import uvicorn

    app = _conformance.create_conformance_app(_conformance.load_scenario())
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


class ConformanceServer:
    """Background uvicorn server bound to a loopback port."""

    def __init__(self) -> None:
        self.port = free_port()
        self._thread = threading.Thread(target=serve, args=(self.port,), daemon=True)

    def __enter__(self) -> ConformanceServer:
        self._thread.start()
        import httpx

        for _ in range(120):
            try:
                if (
                    httpx.get(f"http://127.0.0.1:{self.port}/api/v1/version", timeout=1).status_code
                    == 200
                ):
                    return self
            except Exception:  # noqa: BLE001 - probe loop retries transient startup
                time.sleep(0.25)
        raise SystemExit("conformance server did not start")

    def __exit__(self, *_args: Any) -> None:
        return None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def run_runner(language: str, base_url: str) -> dict[str, Any]:
    """Run one language runner and return its parity JSON."""
    if language == "python":
        return _run_python(base_url)
    if language == "typescript":
        return _run_subprocess(
            [
                "node",
                "--experimental-strip-types",
                str(RUNNERS_DIR / "typescript_runner.mts"),
                base_url,
            ]
        )
    if language == "csharp":
        return _run_subprocess(
            [
                "dotnet",
                "run",
                "--project",
                str(ROOT / "packages" / "sdk-csharp" / "LenGeas.Conformance"),
                base_url,
            ]
        )
    if language == "kotlin":
        return _run_subprocess(
            [
                "gradle",
                "-p",
                str(ROOT / "packages" / "sdk-kotlin"),
                "--console=plain",
                "--no-daemon",
                "-q",
                "conformanceRun",
            ],
            env={"CONFORMANCE_BASE_URL": base_url},
        )
    if language == "swift":
        return _run_subprocess(
            [
                "swift",
                "run",
                "--package-path",
                str(ROOT / "packages" / "sdk-swift"),
                "LenGeasConformance",
                base_url,
            ]
        )
    raise SystemExit(f"unknown conformance language: {language}")


def _run_python(base_url: str) -> dict[str, Any]:
    del base_url
    completed = subprocess.run(
        [sys.executable, str(RUNNERS_DIR / "python_runner.py")],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return {
            "language": "python",
            "status": "fail",
            "detail": completed.stderr.strip() or completed.stdout.strip(),
        }
    line = completed.stdout.strip().splitlines()[-1]
    payload: dict[str, Any] = json.loads(line)
    return payload


def _run_subprocess(command: list[str], env: dict[str, str] | None = None) -> dict[str, Any]:
    import os

    environment = {**os.environ, **(env or {})}
    try:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=900,
            env=environment,
        )
    except FileNotFoundError:
        return {"status": "unavailable", "detail": f"toolchain not found: {command[0]}"}
    lines = [line for line in completed.stdout.strip().splitlines() if line.strip().startswith("{")]
    if completed.returncode != 0 or not lines:
        combined = (completed.stderr.strip()[-6000:], completed.stdout.strip()[-6000:])
        detail = "\n".join(part for part in combined if part)
        return {
            "status": "fail" if completed.returncode != 0 else "unavailable",
            "detail": detail,
        }
    payload: dict[str, Any] = json.loads(lines[-1])
    return payload


def toolchain_available(language: str) -> str | None:
    import shutil
    import subprocess

    if language == "python":
        return sys.executable
    if language == "typescript":
        return shutil.which("node")
    if language == "csharp":
        dotnet = shutil.which("dotnet")
        if dotnet is None:
            return None
        completed = subprocess.run(
            [dotnet, "--list-sdks"], capture_output=True, text=True, check=False, timeout=60
        )
        return dotnet if completed.stdout.strip() else None
    if language == "kotlin":
        return shutil.which("gradle") or shutil.which("gradle.bat")
    if language == "swift":
        return shutil.which("swift")
    return None


def run_languages(languages: list[str], *, required: list[str]) -> dict[str, Any]:
    """Run runners for available languages and report per-language status."""
    results: dict[str, Any] = {}
    with ConformanceServer() as server:
        for language in languages:
            if language not in required and toolchain_available(language) is None:
                results[language] = {"status": "unavailable", "detail": "toolchain not installed"}
                continue
            results[language] = run_runner(language, server.url)
    report = {
        "scenario_id": _conformance.load_scenario()["scenario_id"],
        "results": results,
        "all_required_passed": all(
            results.get(language, {}).get("status") == "pass" for language in required
        ),
    }
    return report


def aggregate(reports_dir: Path, expected_languages: list[str]) -> dict[str, Any]:
    """Verify one parity report per expected language and each status is pass."""
    reports: dict[str, Any] = {}
    for path in sorted(reports_dir.glob("parity-*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        for language, result in payload.get("results", {}).items():
            reports[language] = result.get("status")
    missing = [language for language in expected_languages if language not in reports]
    failed = [language for language in expected_languages if reports.get(language) != "pass"]
    return {
        "languages": reports,
        "missing": missing,
        "failed": failed,
        "all_passed": not missing and not failed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve_parser = subparsers.add_parser("serve")
    serve_parser.add_argument("--port", type=int, default=8788)
    run_parser = subparsers.add_parser("run")
    run_parser.add_argument(
        "--language",
        choices=["python", "typescript", "csharp", "kotlin", "swift", "all"],
        required=True,
    )
    run_parser.add_argument("--output", type=Path, default=None)
    aggregate_parser = subparsers.add_parser("aggregate")
    aggregate_parser.add_argument("--reports", type=Path, required=True)
    aggregate_parser.add_argument(
        "--expected-languages", default="python,typescript,csharp,kotlin,swift"
    )
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.port)
        return 0
    if args.command == "aggregate":
        expected = [item.strip() for item in args.expected_languages.split(",") if item.strip()]
        report = aggregate(args.reports, expected)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["all_passed"] else 1
    languages = (
        ["python", "typescript", "csharp", "kotlin", "swift"]
        if args.language == "all"
        else [args.language]
    )
    report = run_languages(languages, required=languages)
    text = json.dumps(report, indent=2, sort_keys=True)
    print(text)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0 if report["all_required_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
