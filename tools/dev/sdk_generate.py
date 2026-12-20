"""Deterministic multi-language SDK catalog generation from the Phase 07 contract."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CATALOG_PATH = ROOT / "packages" / "schemas" / "sdk" / "v1" / "sdk-catalog.json"
GENERATOR_VERSION = "lengeas-sdk-generator 0.1.0"

PYTHON_TARGET = ROOT / "packages" / "sdk-python" / "lengeas_sdk" / "catalog.py"
TYPESCRIPT_TARGET = ROOT / "packages" / "sdk-typescript" / "src" / "catalog.ts"
CSHARP_TARGET = ROOT / "packages" / "sdk-csharp" / "src" / "LenGeas.Sdk" / "Catalog.cs"
KOTLIN_TARGET = (
    ROOT
    / "packages"
    / "sdk-kotlin"
    / "src"
    / "main"
    / "kotlin"
    / "dev"
    / "lengeas"
    / "sdk"
    / "Catalog.kt"
)
SWIFT_TARGET = ROOT / "packages" / "sdk-swift" / "Sources" / "LenGeasSdk" / "Catalog.swift"


def load_catalog() -> dict[str, Any]:
    catalog: dict[str, Any] = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

    schema = json.loads(
        (ROOT / "packages" / "schemas" / "sdk" / "v1" / "sdk-catalog.schema.json").read_text(
            encoding="utf-8"
        )
    )
    errors = list(Draft202012Validator(schema).iter_errors(catalog))
    if errors:
        raise SystemExit(f"sdk catalog schema validation failed: {errors[0].message}")
    return catalog


def _python(catalog: dict[str, Any]) -> str:
    lines = [
        '"""Generated LenGeas SDK catalog. Do not edit by hand."""',
        "",
        f"# {GENERATOR_VERSION}",
        "from dataclasses import dataclass",
        "",
        f"API_VERSION = {json.dumps(catalog['api_version'])}",
        f"BASE_PATH = {json.dumps(catalog['base_path'])}",
        f"AUTH_HEADER = {json.dumps(catalog['auth_header'])}",
        f"AUTH_SCHEME = {json.dumps(catalog['auth_scheme'])}",
        f"IDEMPOTENCY_HEADER = {json.dumps(catalog['idempotency_header'])}",
        f"VERSION_HEADER = {json.dumps(catalog['version_header'])}",
        f"SDK_VERSION_HEADER = {json.dumps(catalog['sdk_version_header'])}",
        f"REQUEST_ID_HEADER = {json.dumps(catalog['request_id_header'])}",
        f"RETRY_AFTER_HEADER = {json.dumps(catalog['retry_after_header'])}",
        f"ETAG_HEADER = {json.dumps(catalog['etag_header'])}",
        f"IF_MATCH_HEADER = {json.dumps(catalog['if_match_header'])}",
        f"CURSOR_PARAMETER = {json.dumps(catalog['cursor_query_parameter'])}",
        "PATHS: dict[str, tuple[str, str, bool]] = {",
    ]
    for entry in catalog["paths"]:
        requires = "True" if entry.get("requires_idempotency") else "False"
        lines.append(
            f"    {json.dumps(entry['operation_id'])}: ("
            f"{json.dumps(entry['method'])}, "
            f"{json.dumps(entry['template'])}, "
            f"{requires}),"
        )
    lines.append("}")
    lines.append("ERROR_CODES: dict[str, tuple[int, bool]] = {")
    for entry in catalog["error_codes"]:
        lines.append(
            f"    {json.dumps(entry['code'])}: ({entry['http_status']}, {entry['retryable']}),"
        )
    lines.append("}")
    lines.append(f"OPERATION_STATUSES = {json.dumps(catalog['operation_statuses'])}")
    lines.append("EVENT_TYPES: tuple[str, ...] = (")
    for event_type in catalog["event_types"]:
        lines.append(f"    {json.dumps(event_type)},")
    lines.append(")")
    lines.append("WEBSOCKET_FRAMES: dict[str, tuple[str, tuple[str, ...]]] = {")
    for frame in catalog["websocket_frames"]:
        inner = ", ".join(json.dumps(field) for field in frame["fields"])
        if len(frame["fields"]) == 1:
            inner += ","
        lines.append(
            f"    {json.dumps(frame['frame'])}: ({json.dumps(frame['direction'])}, ({inner})),"
        )
    lines.append("}")
    retry = catalog["retry_policy"]
    lines.extend(
        [
            "",
            "",
            "@dataclass(frozen=True, slots=True)",
            "class RetryPolicy:",
            '    """Documented client retry policy."""',
            "",
            "    max_attempts: int",
            "    initial_delay_ms: int",
            "    max_delay_ms: int",
            "    backoff_multiplier: int",
            "    retry_on_statuses: tuple[int, ...]",
            "    respect_retry_after: bool",
            "",
            "",
            f"RETRY_POLICY = RetryPolicy({retry['max_attempts']},"
            f" {retry['initial_delay_ms']}, {retry['max_delay_ms']},"
            f" {retry['backoff_multiplier']},"
            f" ({', '.join(str(item) for item in retry['retry_on_statuses'])},),"
            f" {retry['respect_retry_after']})",
            "",
            "",
            "@dataclass(frozen=True, slots=True)",
            "class Compatibility:",
            '    """SDK-to-API major/minor compatibility contract."""',
            "",
            "    major: int",
            "    minor: int",
            "    patch: int",
            "    additive_optional_response_fields: str",
            "    major_mismatch: str",
            "",
            "",
            f"COMPATIBILITY = Compatibility({compatibility_line(catalog)})",
        ]
    )
    return "\n".join(lines) + "\n"


def compatibility_line(catalog: dict[str, Any]) -> str:
    compatibility = catalog["compatibility"]
    return (
        f"{compatibility['major']}, {compatibility['minor']}, {compatibility['patch']}, "
        f"{json.dumps(compatibility['additive_optional_response_fields'])}, "
        f"{json.dumps(compatibility['major_mismatch'])}"
    )


def _typescript(catalog: dict[str, Any]) -> str:
    lines = [
        "/** Generated LenGeas SDK catalog. Do not edit by hand. */",
        f"// {GENERATOR_VERSION}",
        f"export const API_VERSION = {json.dumps(catalog['api_version'])};",
        f"export const BASE_PATH = {json.dumps(catalog['base_path'])};",
        f"export const AUTH_HEADER = {json.dumps(catalog['auth_header'])};",
        f"export const AUTH_SCHEME = {json.dumps(catalog['auth_scheme'])};",
        f"export const IDEMPOTENCY_HEADER = {json.dumps(catalog['idempotency_header'])};",
        f"export const VERSION_HEADER = {json.dumps(catalog['version_header'])};",
        f"export const SDK_VERSION_HEADER = {json.dumps(catalog['sdk_version_header'])};",
        f"export const REQUEST_ID_HEADER = {json.dumps(catalog['request_id_header'])};",
        f"export const RETRY_AFTER_HEADER = {json.dumps(catalog['retry_after_header'])};",
        f"export const ETAG_HEADER = {json.dumps(catalog['etag_header'])};",
        f"export const IF_MATCH_HEADER = {json.dumps(catalog['if_match_header'])};",
        f"export const CURSOR_PARAMETER = {json.dumps(catalog['cursor_query_parameter'])};",
        "export interface PathEntry {",
        "  method: string;",
        "  template: string;",
        "  requiresIdempotency: boolean;",
        "}",
        "export const PATHS: Record<string, PathEntry> = {",
    ]
    for entry in catalog["paths"]:
        requires = "true" if entry.get("requires_idempotency") else "false"
        lines.append(
            f"  {json.dumps(entry['operation_id'])}: {{ method: {json.dumps(entry['method'])}, "
            f"template: {json.dumps(entry['template'])}, requiresIdempotency: {requires} }},"
        )
    lines.append("};")
    lines.append("export interface ErrorEntry { httpStatus: number; retryable: boolean; }")
    lines.append("export const ERROR_CODES: Record<string, ErrorEntry> = {")
    for entry in catalog["error_codes"]:
        retryable = "true" if entry["retryable"] else "false"
        lines.append(
            f"  {json.dumps(entry['code'])}: {{ httpStatus: {entry['http_status']}, "
            f"retryable: {retryable} }},"
        )
    lines.append("};")
    lines.append(
        f"export const OPERATION_STATUSES = {json.dumps(catalog['operation_statuses'])} as const;"
    )
    lines.append(f"export const EVENT_TYPES = {json.dumps(catalog['event_types'])} as const;")
    lines.append("export interface FrameEntry { direction: string; fields: string[]; }")
    lines.append("export const WEBSOCKET_FRAMES: Record<string, FrameEntry> = {")
    for frame in catalog["websocket_frames"]:
        fields = ", ".join(json.dumps(field) for field in frame["fields"])
        lines.append(
            f"  {json.dumps(frame['frame'])}: {{ direction: {json.dumps(frame['direction'])}, "
            f"fields: [{fields}] }},"
        )
    lines.append("};")
    retry = catalog["retry_policy"]
    lines.append("export interface RetryPolicy {")
    lines.append("  maxAttempts: number;")
    lines.append("  initialDelayMs: number;")
    lines.append("  maxDelayMs: number;")
    lines.append("  backoffMultiplier: number;")
    lines.append("  retryOnStatuses: number[];")
    lines.append("  respectRetryAfter: boolean;")
    lines.append("}")
    lines.append("export const RETRY_POLICY: RetryPolicy = {")
    lines.append(f"  maxAttempts: {retry['max_attempts']},")
    lines.append(f"  initialDelayMs: {retry['initial_delay_ms']},")
    lines.append(f"  maxDelayMs: {retry['max_delay_ms']},")
    lines.append(f"  backoffMultiplier: {retry['backoff_multiplier']},")
    lines.append(f"  retryOnStatuses: {json.dumps(retry['retry_on_statuses'])},")
    lines.append(f"  respectRetryAfter: {str(retry['respect_retry_after']).lower()},")
    lines.append("};")
    compatibility = catalog["compatibility"]
    lines.append("export interface Compatibility {")
    lines.append("  major: number;")
    lines.append("  minor: number;")
    lines.append("  patch: number;")
    lines.append("  additiveOptionalResponseFields: string;")
    lines.append("  majorMismatch: string;")
    lines.append("}")
    lines.append("export const COMPATIBILITY: Compatibility = {")
    lines.append(f"  major: {compatibility['major']},")
    lines.append(f"  minor: {compatibility['minor']},")
    lines.append(f"  patch: {compatibility['patch']},")
    additive = json.dumps(compatibility["additive_optional_response_fields"])
    mismatch = json.dumps(compatibility["major_mismatch"])
    lines.append(f"  additiveOptionalResponseFields: {additive},")
    lines.append(f"  majorMismatch: {mismatch},")
    lines.append("};")
    return "\n".join(lines) + "\n"


def _csharp(catalog: dict[str, Any]) -> str:
    lines = [
        "// Generated LenGeas SDK catalog. Do not edit by hand.",
        f"// {GENERATOR_VERSION}",
        "namespace LenGeas.Sdk;",
        "",
        "public static class Catalog",
        "{",
        f"    public const string ApiVersion = {json.dumps(catalog['api_version'])};",
        f"    public const string BasePath = {json.dumps(catalog['base_path'])};",
        f"    public const string AuthHeader = {json.dumps(catalog['auth_header'])};",
        f"    public const string AuthScheme = {json.dumps(catalog['auth_scheme'])};",
        f"    public const string IdempotencyHeader = {json.dumps(catalog['idempotency_header'])};",
        f"    public const string VersionHeader = {json.dumps(catalog['version_header'])};",
        f"    public const string SdkVersionHeader = {json.dumps(catalog['sdk_version_header'])};",
        f"    public const string RequestIdHeader = {json.dumps(catalog['request_id_header'])};",
        f"    public const string RetryAfterHeader = {json.dumps(catalog['retry_after_header'])};",
        f"    public const string EtagHeader = {json.dumps(catalog['etag_header'])};",
        f"    public const string IfMatchHeader = {json.dumps(catalog['if_match_header'])};",
        f"    public const string CursorParameter = {json.dumps(catalog['cursor_query_parameter'])};",  # noqa: E501
        "",
        "    public sealed record PathEntry("
        "string Method, string Template, bool RequiresIdempotency);",
        "",
        "    public static readonly IReadOnlyDictionary<string, PathEntry> Paths ="
        " new Dictionary<string, PathEntry>",
        "    {",
    ]
    for entry in catalog["paths"]:
        requires = "true" if entry.get("requires_idempotency") else "false"
        lines.append(
            f"        [{json.dumps(entry['operation_id'])}] = new PathEntry("
            f"{json.dumps(entry['method'])}, {json.dumps(entry['template'])}, {requires}),"
        )
    lines.append("    };")
    lines.append("")
    lines.append("    public sealed record ErrorEntry(int HttpStatus, bool Retryable);")
    lines.append("")
    lines.append(
        "    public static readonly IReadOnlyDictionary<string, ErrorEntry> ErrorCodes ="
        " new Dictionary<string, ErrorEntry>"
    )
    lines.append("    {")
    for entry in catalog["error_codes"]:
        retryable = "true" if entry["retryable"] else "false"
        lines.append(
            f"        [{json.dumps(entry['code'])}] = new ErrorEntry("
            f"{entry['http_status']}, {retryable}),"
        )
    lines.append("    };")
    lines.append("")
    statuses = ", ".join(json.dumps(item) for item in catalog["operation_statuses"])
    lines.append(
        "    public static readonly IReadOnlyList<string> OperationStatuses ="
        f" new List<string> {{ {statuses} }};"
    )
    lines.append("")
    lines.append(
        f"    public static readonly IReadOnlyList<string> EventTypes ="
        f" new List<string> {{ {', '.join(json.dumps(t) for t in catalog['event_types'])} }};"
    )
    lines.append("")
    lines.append(
        "    public sealed record FrameEntry(string Direction, IReadOnlyList<string> Fields);"
    )
    lines.append("")
    lines.append(
        "    public static readonly IReadOnlyDictionary<string, FrameEntry> WebSocketFrames ="
        " new Dictionary<string, FrameEntry>"
    )
    lines.append("    {")
    for frame in catalog["websocket_frames"]:
        fields = ", ".join(json.dumps(field) for field in frame["fields"])
        lines.append(
            f"        [{json.dumps(frame['frame'])}] = new FrameEntry("
            f"{json.dumps(frame['direction'])}, new List<string> {{ {fields} }}),"
        )
    lines.append("    };")
    retry = catalog["retry_policy"]
    lines.append("")
    lines.append("    public sealed record RetryPolicy(")
    lines.append("        int MaxAttempts,")
    lines.append("        int InitialDelayMs,")
    lines.append("        int MaxDelayMs,")
    lines.append("        int BackoffMultiplier,")
    lines.append("        IReadOnlyList<int> RetryOnStatuses,")
    lines.append("        bool RespectRetryAfter);")
    lines.append("")
    lines.append(
        f"    public static readonly RetryPolicy Retry = new RetryPolicy({retry['max_attempts']},"
        f" {retry['initial_delay_ms']}, {retry['max_delay_ms']}, {retry['backoff_multiplier']},"
        f" new List<int> {{ {', '.join(str(s) for s in retry['retry_on_statuses'])} }},"
        f" {(str(retry['respect_retry_after']).lower())});"
    )
    compatibility = catalog["compatibility"]
    lines.append("")
    lines.append("    public sealed record Compatibility(")
    lines.append("        int Major,")
    lines.append("        int Minor,")
    lines.append("        int Patch,")
    lines.append("        string AdditiveOptionalResponseFields,")
    lines.append("        string MajorMismatch);")
    lines.append("")
    lines.append(
        f"    public static readonly Compatibility Supported = new Compatibility("
        f"{compatibility['major']}, {compatibility['minor']}, {compatibility['patch']},"
        f" {json.dumps(compatibility['additive_optional_response_fields'])},"
        f" {json.dumps(compatibility['major_mismatch'])});"
    )
    lines.append("}")
    return "\n".join(lines) + "\n"


def _kotlin(catalog: dict[str, Any]) -> str:
    lines = [
        "// Generated LenGeas SDK catalog. Do not edit by hand.",
        f"// {GENERATOR_VERSION}",
        "package dev.lengeas.sdk",
        "",
        "object Catalog {",
        f"    const val API_VERSION = {json.dumps(catalog['api_version'])}",
        f"    const val BASE_PATH = {json.dumps(catalog['base_path'])}",
        f"    const val AUTH_HEADER = {json.dumps(catalog['auth_header'])}",
        f"    const val AUTH_SCHEME = {json.dumps(catalog['auth_scheme'])}",
        f"    const val IDEMPOTENCY_HEADER = {json.dumps(catalog['idempotency_header'])}",
        f"    const val VERSION_HEADER = {json.dumps(catalog['version_header'])}",
        f"    const val SDK_VERSION_HEADER = {json.dumps(catalog['sdk_version_header'])}",
        f"    const val REQUEST_ID_HEADER = {json.dumps(catalog['request_id_header'])}",
        f"    const val RETRY_AFTER_HEADER = {json.dumps(catalog['retry_after_header'])}",
        f"    const val ETAG_HEADER = {json.dumps(catalog['etag_header'])}",
        f"    const val IF_MATCH_HEADER = {json.dumps(catalog['if_match_header'])}",
        f"    const val CURSOR_PARAMETER = {json.dumps(catalog['cursor_query_parameter'])}",
        "",
        "    data class PathEntry(val method: String, val template: String,"
        " val requiresIdempotency: Boolean)",
        "",
        "    val PATHS: Map<String, PathEntry> = mapOf(",
    ]
    for entry in catalog["paths"]:
        requires = "true" if entry.get("requires_idempotency") else "false"
        lines.append(
            f"        {json.dumps(entry['operation_id'])} to PathEntry("
            f"{json.dumps(entry['method'])}, {json.dumps(entry['template'])}, {requires}),"
        )
    lines.append("    )")
    lines.append("")
    lines.append("    data class ErrorEntry(val httpStatus: Int, val retryable: Boolean)")
    lines.append("")
    lines.append("    val ERROR_CODES: Map<String, ErrorEntry> = mapOf(")
    for entry in catalog["error_codes"]:
        retryable = "true" if entry["retryable"] else "false"
        code = json.dumps(entry["code"])
        lines.append(f"        {code} to ErrorEntry({entry['http_status']}, {retryable}),")
    lines.append("    )")
    lines.append("")
    statuses = ", ".join(json.dumps(item) for item in catalog["operation_statuses"])
    lines.append(f"    val OPERATION_STATUSES: List<String> = listOf({statuses})")
    lines.append("")
    events = ", ".join(json.dumps(item) for item in catalog["event_types"])
    lines.append(f"    val EVENT_TYPES: List<String> = listOf({events})")
    lines.append("")
    lines.append("    data class FrameEntry(val direction: String, val fields: List<String>)")
    lines.append("")
    lines.append("    val WEBSOCKET_FRAMES: Map<String, FrameEntry> = mapOf(")
    for frame in catalog["websocket_frames"]:
        fields = ", ".join(json.dumps(field) for field in frame["fields"])
        lines.append(
            f"        {json.dumps(frame['frame'])} to FrameEntry("
            f"{json.dumps(frame['direction'])}, listOf({fields})),"
        )
    lines.append("    )")
    retry = catalog["retry_policy"]
    lines.append("")
    lines.append("    data class RetryPolicy(")
    lines.append("        val maxAttempts: Int,")
    lines.append("        val initialDelayMs: Long,")
    lines.append("        val maxDelayMs: Long,")
    lines.append("        val backoffMultiplier: Long,")
    lines.append("        val retryOnStatuses: List<Int>,")
    lines.append("        val respectRetryAfter: Boolean,")
    lines.append("    )")
    lines.append("")
    statuses_retry = ", ".join(str(item) for item in retry["retry_on_statuses"])
    respect = "true" if retry["respect_retry_after"] else "false"
    lines.append(
        f"    val RETRY_POLICY = RetryPolicy({retry['max_attempts']},"
        f" {retry['initial_delay_ms']}, {retry['max_delay_ms']}, {retry['backoff_multiplier']},"
        f" listOf({statuses_retry}), {respect})"
    )
    compatibility = catalog["compatibility"]
    lines.append("")
    lines.append("    data class Compatibility(")
    lines.append("        val major: Int,")
    lines.append("        val minor: Int,")
    lines.append("        val patch: Int,")
    lines.append("        val additiveOptionalResponseFields: String,")
    lines.append("        val majorMismatch: String,")
    lines.append("    )")
    lines.append("")
    lines.append(
        f"    val COMPATIBILITY = Compatibility({compatibility['major']},"
        f" {compatibility['minor']}, {compatibility['patch']},"
        f" {json.dumps(compatibility['additive_optional_response_fields'])},"
        f" {json.dumps(compatibility['major_mismatch'])})"
    )
    lines.append("}")
    return "\n".join(lines) + "\n"


def _swift(catalog: dict[str, Any]) -> str:
    lines = [
        "// Generated LenGeas SDK catalog. Do not edit by hand.",
        f"// {GENERATOR_VERSION}",
        "",
        "public enum LenGeasCatalog {",
        f"    public static let apiVersion = {json.dumps(catalog['api_version'])}",
        f"    public static let basePath = {json.dumps(catalog['base_path'])}",
        f"    public static let authHeader = {json.dumps(catalog['auth_header'])}",
        f"    public static let authScheme = {json.dumps(catalog['auth_scheme'])}",
        f"    public static let idempotencyHeader = {json.dumps(catalog['idempotency_header'])}",
        f"    public static let versionHeader = {json.dumps(catalog['version_header'])}",
        f"    public static let sdkVersionHeader = {json.dumps(catalog['sdk_version_header'])}",
        f"    public static let requestIdHeader = {json.dumps(catalog['request_id_header'])}",
        f"    public static let retryAfterHeader = {json.dumps(catalog['retry_after_header'])}",
        f"    public static let etagHeader = {json.dumps(catalog['etag_header'])}",
        f"    public static let ifMatchHeader = {json.dumps(catalog['if_match_header'])}",
        f"    public static let cursorParameter = {json.dumps(catalog['cursor_query_parameter'])}",
        "",
        "    public struct PathEntry: Sendable {",
        "        public let method: String",
        "        public let template: String",
        "        public let requiresIdempotency: Bool",
        "    }",
        "",
        "    public static let paths: [String: PathEntry] = [",
    ]
    for entry in catalog["paths"]:
        requires = "true" if entry.get("requires_idempotency") else "false"
        lines.append(
            f"        {json.dumps(entry['operation_id'])}: PathEntry("
            f"method: {json.dumps(entry['method'])}, "
            f"template: {json.dumps(entry['template'])}, requiresIdempotency: {requires}),"
        )
    lines.append("    ]")
    lines.append("")
    lines.append("    public struct ErrorEntry: Sendable {")
    lines.append("        public let httpStatus: Int")
    lines.append("        public let retryable: Bool")
    lines.append("    }")
    lines.append("")
    lines.append("    public static let errorCodes: [String: ErrorEntry] = [")
    for entry in catalog["error_codes"]:
        retryable = "true" if entry["retryable"] else "false"
        lines.append(
            f"        {json.dumps(entry['code'])}: ErrorEntry("
            f"httpStatus: {entry['http_status']}, retryable: {retryable}),"
        )
    lines.append("    ]")
    lines.append("")
    statuses = ", ".join(json.dumps(item) for item in catalog["operation_statuses"])
    lines.append(f"    public static let operationStatuses: [String] = [{statuses}]")
    lines.append("")
    events = ", ".join(json.dumps(item) for item in catalog["event_types"])
    lines.append(f"    public static let eventTypes: [String] = [{events}]")
    lines.append("")
    lines.append("    public struct FrameEntry: Sendable {")
    lines.append("        public let direction: String")
    lines.append("        public let fields: [String]")
    lines.append("    }")
    lines.append("")
    lines.append("    public static let webSocketFrames: [String: FrameEntry] = [")
    for frame in catalog["websocket_frames"]:
        fields = ", ".join(json.dumps(field) for field in frame["fields"])
        lines.append(
            f"        {json.dumps(frame['frame'])}: FrameEntry("
            f"direction: {json.dumps(frame['direction'])}, fields: [{fields}]),"
        )
    lines.append("    ]")
    retry = catalog["retry_policy"]
    lines.append("")
    lines.append("    public struct RetryPolicy: Sendable {")
    lines.append("        public let maxAttempts: Int")
    lines.append("        public let initialDelayMs: Int")
    lines.append("        public let maxDelayMs: Int")
    lines.append("        public let backoffMultiplier: Int")
    lines.append("        public let retryOnStatuses: [Int]")
    lines.append("        public let respectRetryAfter: Bool")
    lines.append("    }")
    lines.append("")
    statuses_retry = ", ".join(str(item) for item in retry["retry_on_statuses"])
    respect = "true" if retry["respect_retry_after"] else "false"
    lines.append(
        f"    public static let retryPolicy = RetryPolicy("
        f"maxAttempts: {retry['max_attempts']}, "
        f"initialDelayMs: {retry['initial_delay_ms']}, "
        f"maxDelayMs: {retry['max_delay_ms']}, "
        f"backoffMultiplier: {retry['backoff_multiplier']}, "
        f"retryOnStatuses: [{statuses_retry}], respectRetryAfter: {respect})"
    )
    compatibility = catalog["compatibility"]
    lines.append("")
    lines.append("    public struct Compatibility: Sendable {")
    lines.append("        public let major: Int")
    lines.append("        public let minor: Int")
    lines.append("        public let patch: Int")
    lines.append("        public let additiveOptionalResponseFields: String")
    lines.append("        public let majorMismatch: String")
    lines.append("    }")
    lines.append("")
    additive = json.dumps(compatibility["additive_optional_response_fields"])
    mismatch = json.dumps(compatibility["major_mismatch"])
    lines.append(
        f"    public static let compatibility = Compatibility("
        f"major: {compatibility['major']}, minor: {compatibility['minor']}, "
        f"patch: {compatibility['patch']}, "
        f"additiveOptionalResponseFields: {additive}, "
        f"majorMismatch: {mismatch})"
    )
    lines.append("}")
    return "\n".join(lines) + "\n"


def generate() -> None:
    catalog = load_catalog()
    targets = {
        PYTHON_TARGET: _python(catalog),
        TYPESCRIPT_TARGET: _typescript(catalog),
        CSHARP_TARGET: _csharp(catalog),
        KOTLIN_TARGET: _kotlin(catalog),
        SWIFT_TARGET: _swift(catalog),
    }
    for path, content in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        previous = path.read_text(encoding="utf-8") if path.exists() else None
        if previous == content:
            continue
        path.write_text(content, encoding="utf-8", newline="\n")
    import subprocess

    completed = subprocess.run(
        ["uv", "run", "--frozen", "ruff", "format", str(PYTHON_TARGET)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(f"generated catalog formatting failed: {completed.stderr}")
    print(f"PASS sdk:generate: {len(targets)} catalogs regenerated from {CATALOG_PATH.name}")


if __name__ == "__main__":
    generate()
