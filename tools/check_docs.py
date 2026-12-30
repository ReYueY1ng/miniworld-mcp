#!/usr/bin/env python3
"""Verify knowledge-base path citations and tool counts against the registry.

Inline code spans in ``knowledge/*.md`` and ``README.md`` are treated as path
citations when they look like a file or directory. A citation must resolve
against the repository (or the plugin directory), or against the decompiled
game dump selected by ``MINIWORLD_MCP_DUMPS`` (legacy ``MWRC_DUMPS`` is also
accepted). Dump citations skip explicitly when the variable is unset, so an
offline checkout still verifies repository paths.

Absolute paths, ``~``, globs, spaces and parent-directory escapes are rejected
outright: documentation must cite paths relative to the repository or the dump
root.

Tool counts are parsed from the same files and compared with the registry:
``tool_defs.TOOL_DEFS`` plus the ``surface`` rows of
``contract/official_catalog.json``. The expected numbers are derived here, never
hardcoded, so a stale count in prose fails without editing this script.

Usage:
    python tools/check_docs.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = PLUGIN_DIR.parent
CATALOG_PATH = PLUGIN_DIR / "contract" / "official_catalog.json"
TOOL_DEFS_PATH = PLUGIN_DIR / "tool_defs.py"
DUMP_ENV = "MINIWORLD_MCP_DUMPS"
LEGACY_DUMP_ENV = "MWRC_DUMPS"

DOC_PATHS = (PLUGIN_DIR / "README.md", *sorted((PLUGIN_DIR / "knowledge").glob("*.md")))
COUNT_DOCS = frozenset({"README.md", "knowledge/api_index.md", "knowledge/refactor-migration.md"})

EXTENSIONS = frozenset(
    {".csv", ".json", ".lua", ".md", ".py", ".sh", ".toml", ".txt", ".yaml", ".yml"}
)
REPO_PREFIXES = (
    ".omo/",
    "./",
    "../",
    "client/",
    "contract/",
    "docs/",
    "knowledge/",
    "lua_injector/",
    "mwrc/",
    "plugins/",
    "src/",
    "tests/",
    "tools/",
)
DUMP_PREFIXES = ("dumpscripts/", "luascript/")
MCP_METHODS = frozenset(
    {"prompts/list", "resources/list", "resources/read", "tools/call", "tools/list"}
)
SKIP_DIRS = frozenset(
    {".git", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".venv", "__pycache__", "node_modules"}
)
SHELL_COMMANDS = frozenset(
    {"bash", "bun", "git", "npm", "pip", "pip3", "python", "python3", "pytest", "sh", "uv"}
)

INLINE_CODE = re.compile(r"`([^`\n]+)`")
COUNT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (category, re.compile(pattern, re.IGNORECASE))
    for category, pattern in (
        ("native_exact", r"(?P<n>\d+)\s+(?:exact-name|同名)\s+(?:native\s+)?(?:tools?|工具)?"),
        (
            "native",
            r"(?P<n>\d+)\s*(?:个)?\s*(?:native|原生|核心)"
            r"(?:\s+plugin)?(?:\s+(?:tools?|工具))?",
        ),
        (
            "native",
            r"(?:native|原生|核心)\s*(?:plugin\s+)?(?:tools?\s*)?"
            r"[\uff1a:=]?\s*(?P<n>\d+)",
        ),
        ("native", r"(?P<n>\d+)\s*个(?:原生|核心)(?:插件)?工具"),
        ("native", r"\bTOOL_DEFS\s*\((?P<n>\d+)\)"),
        ("facades", r"(?P<n>\d+)\s+facades?\b"),
        ("facades", r"(?P<n>\d+)\s*个(?:[A-Za-z/]+\s*)?门面(?![\/\uff0f])"),
        ("handlers", r"(?P<n>\d+)-handler\b"),
        ("handlers", r"(?P<n>\d+)\s+(?:registered\s+)?handlers?\b"),
        ("handlers", r"(?:底层\s*)?handler\s*共\s*(?P<n>\d+)\s*个"),
        ("native", r"工具列表\s*[\uff08(]\s*(?P<n>\d+)\s*个"),
        ("native", r"原生工具(?:总计|合计)\s*[\uff1a:=]?\s*\|?\s*(?P<n>\d+)"),
        (
            "bridged",
            r"(?P<n>\d+)\s*(?:个)?\s*(?:tools?\s+)?(?:bridged|桥接)"
            r"(?:\s+(?:tools?|工具))?",
        ),
        ("bridged", r"(?:bridged|桥接)\s*(?:tools?\s*)?[\uff1a:=]?\s*(?P<n>\d+)"),
        ("bridged", r"(?P<n>\d+)\s*个(?:桥接|bridged)\s*工具"),
        ("bridged", r"\bBRIDGED_TOOL_DEFS\s*\((?P<n>\d+)\)"),
        (
            "folded",
            r"(?P<n>\d+)\s+(?:official\s+)?(?:names?|rows?)"
            r"(?:\s+[a-z][a-z-]*){0,6}\s+(?:are\s+)?folded",
        ),
        ("folded", r"(?P<n>\d+)\s*个(?:官方名|旧名|折叠名)"),
        ("folded", r"(?:folded|折叠)(?:\s+[^\d]{1,20})?(?P<n>\d+)"),
    )
)
TOTAL_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(?P<n>\d+)\s*(?:个)?\s*(?:advertised\s+|MCP\s+|public\s+|plugin\s+)*tools?\b",
        r"(?P<n>\d+)-tool\b",
        r"(?P<n>\d+)\s*个(?:MCP\s*)?工具",
        r"(?:工具总数|工具数量|tool count|total tools)\s*[\uff1a:=]\s*\|?\s*(?P<n>\d+)",
        r"(?:总计|合计)\s*[\uff1a:=]?\s*\|?\s*(?P<n>\d+)",
    )
)


@dataclass(frozen=True)
class Violation:
    """One documentation defect, rendered with its file and line."""

    path: Path
    line: int
    message: str

    def __str__(self) -> str:
        location = self.path.relative_to(REPO_DIR)
        return f"{location}:{self.line}: {self.message}"


@dataclass(frozen=True)
class CountClaim:
    """A number in prose that claims a registry size."""

    category: str
    value: int


class DumpIndex:
    """Path index for the decompiled dump, built once when the dump env is set."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files: set[str] = set()
        self.dirs: set[str] = set()
        for current, dirnames, filenames in os.walk(root):
            base = Path(current).relative_to(root).as_posix()
            prefix = "" if base == "." else f"{base}/"
            self.dirs.update(f"{prefix}{name}" for name in dirnames)
            self.files.update(f"{prefix}{name}" for name in filenames)

    def has(self, target: str, *, is_dir: bool) -> bool:
        target = target.strip("/")
        if is_dir:
            return target in self.dirs or any(
                path == target or path.endswith(f"/{target}") for path in self.dirs
            )
        if target in self.files:
            return True
        if "/" in target and any(path.endswith(f"/{target}") for path in self.files):
            return True
        name = target.rsplit("/", 1)[-1]
        return any(path.rsplit("/", 1)[-1] == name for path in self.files)


def load_registry() -> dict[str, int]:
    """Derive every expected count from the code registry and the catalog."""
    spec = importlib.util.spec_from_file_location("check_docs_tool_defs", TOOL_DEFS_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {TOOL_DEFS_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    rows = catalog["tools"]
    by_surface: dict[str, int] = {}
    for row in rows:
        surface = str(row.get("surface", ""))
        by_surface[surface] = by_surface.get(surface, 0) + 1

    merged_path = PLUGIN_DIR / "merged_tools.py"
    merged_spec = importlib.util.spec_from_file_location("check_docs_merged", merged_path)
    if merged_spec is None or merged_spec.loader is None:
        raise RuntimeError(f"cannot load {merged_path}")
    merged = importlib.util.module_from_spec(merged_spec)
    sys.modules[merged_spec.name] = merged
    merged_spec.loader.exec_module(merged)

    host_path = PLUGIN_DIR / "host_tools.py"
    host_spec = importlib.util.spec_from_file_location("check_docs_host_tools", host_path)
    if host_spec is None or host_spec.loader is None:
        raise RuntimeError(f"cannot load {host_path}")
    host = importlib.util.module_from_spec(host_spec)
    sys.modules[host_spec.name] = host
    host_spec.loader.exec_module(host)

    native = len(module.TOOL_DEFS)
    bridged = by_surface.get("bridged", 0)
    if len(module.BRIDGED_TOOL_DEFS) != bridged:
        raise RuntimeError(
            "registry mismatch: tool_defs.BRIDGED_TOOL_DEFS has "
            f"{len(module.BRIDGED_TOOL_DEFS)} entries but the catalog has {bridged} bridged rows"
        )
    if catalog.get("tool_count") != len(rows):
        raise RuntimeError(
            f"catalog mismatch: tool_count={catalog.get('tool_count')} but {len(rows)} rows"
        )
    catalog_names = {str(row["name"]) for row in rows}
    native_names = {definition.name for definition in module.TOOL_DEFS}
    covered = {target.tool for facade in merged.FACADES for _, target in facade.targets}
    covered |= set(merged.RETIRED)
    advertised = (
        len(merged.FACADES)
        + len(host.HOST_TOOLS)
        + len((native_names | {td.name for td in module.BRIDGED_TOOL_DEFS}) - covered)
    )
    return {
        "advertised": advertised,
        "bridged": bridged,
        "catalog": len(rows),
        "facades": len(merged.FACADES),
        "folded": by_surface.get("folded", 0),
        "handlers": native + bridged,
        "native": native,
        "native_exact": len(native_names & catalog_names),
        "total": advertised,
    }


def _repo_name_index() -> dict[str, Path]:
    index: dict[str, Path] = {}
    for current, dirnames, filenames in os.walk(REPO_DIR):
        dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS]
        for name in filenames:
            index.setdefault(name, Path(current) / name)
    return index


def _looks_like_path(text: str) -> bool:
    if not text or text in MCP_METHODS:
        return False
    if text.startswith(("http://", "https://")):
        return False
    if any(char in text for char in "():"):
        return False
    if text.split()[0] in SHELL_COMMANDS:
        return False
    is_dir = text.endswith("/")
    has_extension = Path(text.rstrip("/")).suffix.lower() in EXTENSIONS
    if text.startswith("/") and not is_dir and not has_extension:
        return False
    has_meta = any(char in text for char in "*?[]{}~\\") or any(char.isspace() for char in text)
    if has_meta:
        return "/" in text or has_extension
    if is_dir or has_extension:
        return True
    return text.startswith(REPO_PREFIXES + DUMP_PREFIXES)


def _inside_repo(path: Path) -> bool:
    return path == REPO_DIR or REPO_DIR in path.parents


def _iter_inline_spans(text: str) -> tuple[tuple[int, str], ...]:
    spans: list[tuple[int, str]] = []
    fence: str | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.lstrip()
        marker = stripped[:3]
        if marker in {"```", "~~~"}:
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is not None:
            continue
        spans.extend((number, match.group(1)) for match in INLINE_CODE.finditer(raw))
    return tuple(spans)


def _check_citation(
    span: str,
    *,
    dump: DumpIndex | None,
    repo_names: dict[str, Path],
) -> str | None:
    """Return a failure message, or ``None`` when the citation resolves."""
    candidate = span.split("::", 1)[0].strip()
    if not _looks_like_path(candidate):
        return None
    if candidate.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", candidate):
        return (
            f"absolute path citation `{candidate}`; cite a repository- or {DUMP_ENV}-relative path"
        )
    if "~" in candidate:
        return f"malformed path citation `{candidate}`: `~` is not allowed"
    if any(char in candidate for char in "*?[]{}"):
        return f"malformed path citation `{candidate}`: globs are not allowed"
    if "\\" in candidate:
        return f"malformed path citation `{candidate}`: backslashes are not allowed"
    if any(char.isspace() for char in candidate):
        return f"malformed path citation `{candidate}`: spaces are not allowed"

    is_dir = candidate.endswith("/")
    target = candidate.rstrip("/")
    resolved = [(REPO_DIR / target).resolve(), (PLUGIN_DIR / target).resolve()]
    if any(_inside_repo(path) and path.exists() for path in resolved):
        return None
    if candidate.startswith(REPO_PREFIXES):
        if not any(_inside_repo(path) for path in resolved):
            return f"path citation `{candidate}` escapes the repository"
        return f"broken repository citation `{candidate}`: no such file or directory"
    if "/" not in target:
        match = repo_names.get(target)
        if match is not None:
            return None
    if dump is None:
        return None
    if dump.has(target, is_dir=is_dir):
        return None
    return f"broken dump citation `{candidate}`: not found under {DUMP_ENV}"


def _find_count_claims(line: str) -> tuple[CountClaim, ...]:
    clean = re.sub(r"[*`]", "", line)
    claimed: list[CountClaim] = []
    used: list[tuple[int, int]] = []
    for category, pattern in COUNT_PATTERNS:
        for match in pattern.finditer(clean):
            if any(match.start() < end and start < match.end() for start, end in used):
                continue
            used.append((match.start(), match.end()))
            claimed.append(CountClaim(category, int(match.group("n"))))
    for pattern in TOTAL_PATTERNS:
        for match in pattern.finditer(clean):
            if any(match.start() < end and start < match.end() for start, end in used):
                continue
            used.append((match.start(), match.end()))
            claimed.append(CountClaim("total", int(match.group("n"))))
    return tuple(claimed)


def _iter_count_blocks(text: str) -> tuple[tuple[int, str], ...]:
    blocks: list[tuple[int, str]] = []
    start: int | None = None
    parts: list[str] = []

    def flush() -> None:
        nonlocal start, parts
        if start is not None:
            blocks.append((start, " ".join(parts)))
        start = None
        parts = []

    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped:
            flush()
            continue
        if stripped.startswith(("|", "- ", "* ", "#")):
            flush()
            blocks.append((number, stripped))
            continue
        if start is None:
            start = number
        parts.append(stripped)
    flush()
    return tuple(blocks)


def check_document(
    path: Path,
    *,
    registry: dict[str, int],
    dump: DumpIndex | None,
    repo_names: dict[str, Path],
) -> tuple[list[Violation], int, int]:
    """Check one document; return violations plus citation and claim totals."""
    text = path.read_text(encoding="utf-8")
    violations: list[Violation] = []
    citations = 0

    for number, span in _iter_inline_spans(text):
        candidate = span.split("::", 1)[0].strip()
        if not _looks_like_path(candidate):
            continue
        citations += 1
        failure = _check_citation(span, dump=dump, repo_names=repo_names)
        if failure is not None:
            violations.append(Violation(path, number, failure))

    claims = 0
    has_total = False
    for number, block in _iter_count_blocks(text):
        for claim in _find_count_claims(block):
            claims += 1
            if claim.category == "total":
                has_total = True
            expected = registry.get(claim.category)
            if expected is None:
                violations.append(
                    Violation(path, number, f"unknown count category `{claim.category}`")
                )
            elif claim.value != expected:
                violations.append(
                    Violation(
                        path,
                        number,
                        f"stale tool count {claim.value} for {claim.category}; "
                        f"registry has {expected}",
                    )
                )

    relative = path.relative_to(PLUGIN_DIR).as_posix()
    if relative in COUNT_DOCS and not has_total:
        violations.append(Violation(path, 1, "missing a total tool-count claim"))
    return violations, citations, claims


def main() -> int:
    """Run every documentation check; exit non-zero on the first bad document."""
    try:
        registry = load_registry()
    except (OSError, RuntimeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    dump_name = next(
        (name for name in (DUMP_ENV, LEGACY_DUMP_ENV) if os.environ.get(name, "").strip()),
        DUMP_ENV,
    )
    raw_dump = os.environ.get(dump_name, "").strip()
    dump: DumpIndex | None = None
    if raw_dump:
        dump_path = Path(raw_dump).expanduser()
        if not dump_path.is_dir():
            print(f"ERROR: {dump_name}={raw_dump!r} is not a directory", file=sys.stderr)
            return 2
        dump = DumpIndex(dump_path)

    repo_names = _repo_name_index()
    documents = [path for path in DOC_PATHS if path.is_file()]
    violations: list[Violation] = []
    citations = 0
    claims = 0
    for path in documents:
        found, found_citations, found_claims = check_document(
            path, registry=registry, dump=dump, repo_names=repo_names
        )
        violations.extend(found)
        citations += found_citations
        claims += found_claims

    dump_state = (
        str(dump.root) if dump is not None else f"unset ({DUMP_ENV}); dump citations skipped"
    )
    print(
        f"checked {len(documents)} documents, {citations} path citations, "
        f"{claims} tool-count claims; dump: {dump_state}"
    )
    for violation in violations:
        print(f"ERROR: {violation}", file=sys.stderr)
    if violations:
        print(f"FAIL: {len(violations)} documentation problem(s)", file=sys.stderr)
        return 1
    print("OK: documentation citations and counts match the registry")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
