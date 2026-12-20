"""SDK release tooling: build immutable prerelease packages and verify installs."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ROOT / "packages"


def run(command: list[str], cwd: Path | None = None, timeout: int = 900) -> tuple[int, str]:
    completed = subprocess.run(
        command,
        cwd=cwd or ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return completed.returncode, (completed.stdout + completed.stderr).strip()


def tool(name: str, windows_name: str | None = None) -> str | None:
    import platform

    candidate = windows_name or name
    return shutil.which(candidate) if platform.system() == "Windows" else shutil.which(name)


def build_python(output: Path) -> dict[str, Any]:
    code, log = run(["uv", "build", str(PACKAGES / "sdk-python"), "--out-dir", str(output)])
    ignore_file = output / ".gitignore"
    if ignore_file.exists():
        ignore_file.unlink()
    wheels = sorted(output.glob("lengeas_sdk-*.whl")) + sorted(output.glob("lengeas_sdk-*.tar.gz"))
    return {
        "language": "python",
        "status": "pass" if code == 0 and wheels else "fail",
        "detail": log[-2000:],
    }


def build_typescript(output: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="lengeas-ts-build-") as temp:
        stage = Path(temp) / "sdk"
        stage.mkdir()
        source = PACKAGES / "sdk-typescript" / "src"
        (stage / "src").mkdir()
        for path in sorted(source.glob("*.ts")):
            if path.name == "definition-v0_1.ts":
                continue
            text = path.read_text(encoding="utf-8")
            text = text.replace('.ts"', '.js"')
            (stage / "src" / path.name).write_text(text, encoding="utf-8", newline="\n")
        build_config = {
            "compilerOptions": {
                "target": "ES2022",
                "module": "NodeNext",
                "moduleResolution": "NodeNext",
                "strict": True,
                "declaration": True,
                "skipLibCheck": True,
                "outDir": "dist",
            },
            "include": ["src/**/*.ts"],
        }
        (stage / "tsconfig.build.json").write_text(
            json.dumps(build_config, indent=2), encoding="utf-8", newline="\n"
        )
        package = {
            "name": "@lengeas/sdk-typescript",
            "version": "0.1.0-alpha1",
            "type": "module",
            "main": "dist/index.js",
            "types": "dist/index.d.ts",
            "files": ["dist"],
            "engines": {"node": "22.16.0"},
        }
        (stage / "package.json").write_text(
            json.dumps(package, indent=2), encoding="utf-8", newline="\n"
        )
        node = tool("node")
        if node is None:
            return {"language": "typescript", "status": "unavailable", "detail": "node not found"}
        code, log = run(
            [
                node,
                f"{ROOT}/node_modules/typescript/bin/tsc",
                "-p",
                str(stage / "tsconfig.build.json"),
            ],
            cwd=ROOT,
        )
        if code != 0 or not (stage / "dist").exists():
            return {"language": "typescript", "status": "fail", "detail": log[-2000:]}
        code, log = run(
            [
                "npm.cmd" if sys.platform == "win32" else "npm",
                "pack",
                str(stage),
                "--pack-destination",
                str(output),
            ]
        )
        tarballs = sorted(output.glob("lengeas-sdk-typescript-*.tgz"))
        return {
            "language": "typescript",
            "status": "pass" if code == 0 and tarballs else "fail",
            "detail": log[-2000:],
        }


def build_csharp(output: Path) -> dict[str, Any]:
    dotnet = tool("dotnet")
    if dotnet is None:
        return {"language": "csharp", "status": "unavailable", "detail": "dotnet not found"}
    probe, probe_log = run([dotnet, "--list-sdks"], timeout=60)
    if not probe_log.strip():
        return {"language": "csharp", "status": "unavailable", "detail": "no dotnet SDK installed"}
    code, log = run([dotnet, "pack", str(PACKAGES / "sdk-csharp" / "src" / "LenGeas.Sdk")])
    if code != 0:
        return {"language": "csharp", "status": "fail", "detail": log[-2000:]}
    for package in (PACKAGES / "sdk-csharp" / "src" / "LenGeas.Sdk" / "bin").rglob("*.nupkg"):
        shutil.copy2(package, output / package.name)
    packages = sorted(
        path for path in output.glob("*.nupkg") if path.name.lower().startswith("lengeas.sdk.")
    )
    return {"language": "csharp", "status": "pass" if packages else "fail", "detail": log[-2000:]}


def build_kotlin(output: Path) -> dict[str, Any]:
    gradle = tool("gradle", "gradle.bat")
    if gradle is None:
        return {"language": "kotlin", "status": "unavailable", "detail": "gradle not found"}
    code, log = run(
        [gradle, "-p", str(PACKAGES / "sdk-kotlin"), "--console=plain", "--no-daemon", "-q", "jar"]
    )
    jars = sorted((PACKAGES / "sdk-kotlin" / "build" / "libs").glob("*.jar")) if code == 0 else []
    for jar in jars:
        shutil.copy2(jar, output / jar.name)
    return {
        "language": "kotlin",
        "status": "pass" if code == 0 and jars else "fail",
        "detail": log[-2000:],
    }


def build_swift(output: Path) -> dict[str, Any]:
    swift = tool("swift")
    if swift is None:
        return {"language": "swift", "status": "unavailable", "detail": "swift not found"}
    code, log = run([swift, "build", "--package-path", str(PACKAGES / "sdk-swift")])
    return {"language": "swift", "status": "pass" if code == 0 else "fail", "detail": log[-2000:]}


def verify_install_python(packages_dir: Path) -> dict[str, Any]:
    wheel = next(iter(sorted(packages_dir.glob("lengeas_sdk-*.whl"))), None)
    if wheel is None:
        return {"language": "python", "status": "fail", "detail": "wheel missing"}
    with tempfile.TemporaryDirectory(prefix="lengeas-py-install-") as temp:
        venv_dir = Path(temp) / "venv"
        venv.create(venv_dir, with_pip=True)
        python = venv_dir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        code, log = run(["uv", "pip", "install", "--python", str(python), str(wheel)])
        if code != 0:
            return {"language": "python", "status": "fail", "detail": log[-2000:]}
        sample = (
            "from lengeas_sdk import LenGeasClient, OfflineJournal, EventEnvelope\n"
            "assert LenGeasClient and OfflineJournal and EventEnvelope\n"
            "print('ok')\n"
        )
        code, log = run([str(python), "-c", sample])
        return {
            "language": "python",
            "status": "pass" if code == 0 and "ok" in log else "fail",
            "detail": log[-500:],
        }


def verify_install_typescript(packages_dir: Path) -> dict[str, Any]:
    tarball = next(iter(sorted(packages_dir.glob("lengeas-sdk-typescript-*.tgz"))), None)
    if tarball is None:
        return {"language": "typescript", "status": "fail", "detail": "tarball missing"}
    node = tool("node")
    npm = tool("npm", "npm.cmd")
    if node is None or npm is None:
        return {
            "language": "typescript",
            "status": "unavailable",
            "detail": "node toolchain missing",
        }
    with tempfile.TemporaryDirectory(prefix="lengeas-ts-install-") as temp:
        project = Path(temp) / "sample"
        project.mkdir()
        (project / "package.json").write_text(
            json.dumps({"name": "sample", "private": True, "type": "module"}, indent=2),
            encoding="utf-8",
            newline="\n",
        )
        code, log = run([npm, "install", str(tarball.absolute())], cwd=project)
        if code != 0:
            return {"language": "typescript", "status": "fail", "detail": log[-2000:]}
        sample = (
            "import { LenGeasClient, OfflineJournal } from '@lengeas/sdk-typescript';\n"
            "if (typeof LenGeasClient !== 'function' || typeof OfflineJournal !== 'function') {\n"
            "  throw new Error('sdk surface missing');\n"
            "}\n"
            "console.log('ok');\n"
        )
        (project / "sample.mjs").write_text(sample, encoding="utf-8", newline="\n")
        code, log = run([node, str(project / "sample.mjs")], cwd=project)
        return {
            "language": "typescript",
            "status": "pass" if code == 0 and "ok" in log else "fail",
            "detail": log[-1000:],
        }


def verify_install_csharp(packages_dir: Path) -> dict[str, Any]:
    dotnet = tool("dotnet")
    if dotnet is None:
        return {"language": "csharp", "status": "unavailable", "detail": "dotnet not found"}
    _, probe_log = run([dotnet, "--list-sdks"], timeout=60)
    if not probe_log.strip():
        return {"language": "csharp", "status": "unavailable", "detail": "no dotnet SDK installed"}
    package = next(
        iter(
            sorted(
                path
                for path in packages_dir.glob("*.nupkg")
                if path.name.lower().startswith("lengeas.sdk.")
            )
        ),
        None,
    )
    if package is None:
        return {"language": "csharp", "status": "fail", "detail": "nupkg missing"}
    with tempfile.TemporaryDirectory(prefix="lengeas-cs-install-") as temp:
        project = Path(temp) / "sample"
        code, log = run([dotnet, "new", "console", "-o", str(project)])
        if code != 0:
            return {"language": "csharp", "status": "fail", "detail": log[-2000:]}
        code, log = run(
            [
                dotnet,
                "add",
                str(project),
                "package",
                "LenGeas.Sdk",
                "--version",
                "0.1.0-alpha1",
                "--source",
                str(packages_dir.absolute()),
            ]
        )
        if code != 0:
            return {"language": "csharp", "status": "fail", "detail": log[-2000:]}
        program = """
using LenGeas.Sdk;
Console.WriteLine(typeof(LenGeasClient).FullName is null ? "missing" : "ok");
"""
        (project / "Program.cs").write_text(program, encoding="utf-8", newline="\n")
        code, log = run([dotnet, "run", "--project", str(project)])
        return {
            "language": "csharp",
            "status": "pass" if code == 0 and "ok" in log else "fail",
            "detail": log[-1000:],
        }


def build(output: Path) -> dict[str, Any]:
    results = [
        build_python(output),
        build_typescript(output),
        build_csharp(output),
        build_kotlin(output),
        build_swift(output),
    ]
    report = {
        "artifacts": sorted(path.name for path in output.iterdir() if path.is_file()),
        "results": results,
        "all_built": all(item["status"] in {"pass", "unavailable"} for item in results),
    }
    return report


def verify_install(packages_dir: Path, output: Path) -> dict[str, Any]:
    results = [
        verify_install_python(packages_dir),
        verify_install_typescript(packages_dir),
        verify_install_csharp(packages_dir),
    ]
    report = {
        "results": results,
        "all_installed": all(item["status"] in {"pass", "unavailable"} for item in results),
    }
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    build_parser = subparsers.add_parser("build")
    build_parser.add_argument("--output", type=Path, required=True)
    install_parser = subparsers.add_parser("verify-install")
    install_parser.add_argument("--packages", type=Path, required=True)
    install_parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        args.output.mkdir(parents=True, exist_ok=True)
        report = build(args.output)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["all_built"] else 1
    report = verify_install(args.packages, args.output)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["all_installed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
