#!/usr/bin/env -S uv run --quiet
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6.0"]
# ///
"""Pass-1 atomic-token validation for Claude Code SKILL.md files.

Runs 11 deterministic checks anchored in official Anthropic skill specifications.
Outputs JSON to stdout. Exit code 0 if no critical fails, 1 otherwise.

Usage:
    uv run lint.py <path-to-SKILL.md>

Token reference: see ../SKILL.md for full token documentation.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

NAME_MAX = 64
DESCRIPTION_MAX = 1024
COMBINED_MAX = 1536
BODY_LINES_MAX = 500
NAME_PATTERN = re.compile(r"^[a-z0-9-]+$")
RESERVED_WORDS = {"anthropic", "claude"}

# Detect first-person ("I am", "I'll", "we") and second-person ("you can", "your skill")
# as the description's grammatical subject. Scoped narrowly to avoid false positives
# on substrings inside compound words.
POV_BAD = re.compile(
    r"\b(I'?m|I am|I'?ll|I will|I can|I'?ve|We |Our |You |Your |You'?ll|You can|You should|You must)\b"
)

SEVERITY_ORDER = ["critical", "high", "medium", "low"]


@dataclass
class TokenResult:
    name: str
    passed: bool
    severity: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"pass": self.passed}
        if not self.passed and self.severity:
            out["severity"] = self.severity
        out.update(self.details)
        return out


def parse_skill_file(path: Path) -> tuple[dict[str, Any], str, int]:
    """Return (frontmatter_dict, body_text, body_line_count)."""
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        return {}, raw, raw.count("\n") + 1

    parts = raw.split("---", 2)
    if len(parts) < 3:
        return {}, raw, raw.count("\n") + 1

    try:
        frontmatter = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        frontmatter = {}

    body = parts[2].lstrip("\n")
    body_lines = body.count("\n") + (0 if body.endswith("\n") else 1)
    return frontmatter, body, body_lines


def check_name(fm: dict[str, Any]) -> list[TokenResult]:
    results = []
    name = fm.get("name")

    results.append(
        TokenResult(
            "name.exists",
            passed=bool(name),
            severity="critical" if not name else None,
            details={"location": "frontmatter:name"} if not name else {},
        )
    )

    if not name:
        results.append(TokenResult("name.format", passed=False, severity="critical",
                                   details={"reason": "name field missing"}))
        return results

    name_str = str(name)
    issues = []
    if len(name_str) > NAME_MAX:
        issues.append(f"length {len(name_str)} > {NAME_MAX}")
    if not NAME_PATTERN.match(name_str):
        issues.append("must be lowercase + digits + hyphens only")
    if name_str.lower() in RESERVED_WORDS:
        issues.append(f"reserved word: {name_str}")
    for reserved in RESERVED_WORDS:
        if reserved in name_str.lower() and name_str.lower() != reserved:
            issues.append(f"contains reserved substring: {reserved}")

    results.append(
        TokenResult(
            "name.format",
            passed=not issues,
            severity="critical" if issues else None,
            details={"issues": issues, "actual": name_str} if issues else {"actual": name_str},
        )
    )
    return results


def check_description(fm: dict[str, Any]) -> list[TokenResult]:
    results = []
    desc = fm.get("description")

    results.append(
        TokenResult(
            "description.exists",
            passed=bool(desc),
            severity="critical" if not desc else None,
            details={"location": "frontmatter:description"} if not desc else {},
        )
    )

    if not desc:
        results.append(TokenResult("description.length", passed=False, severity="critical",
                                   details={"reason": "description field missing"}))
        results.append(TokenResult("description.pov", passed=False, severity="critical",
                                   details={"reason": "description field missing"}))
        return results

    desc_str = str(desc)
    desc_len = len(desc_str)

    results.append(
        TokenResult(
            "description.length",
            passed=desc_len <= DESCRIPTION_MAX,
            severity="critical" if desc_len > DESCRIPTION_MAX else None,
            details={
                "actual": desc_len,
                "limit": DESCRIPTION_MAX,
                "location": "frontmatter:description",
            },
        )
    )

    pov_violations = POV_BAD.findall(desc_str)
    results.append(
        TokenResult(
            "description.pov",
            passed=not pov_violations,
            severity="critical" if pov_violations else None,
            details={
                "violations": pov_violations,
                "location": "frontmatter:description",
                "fix": "rewrite in third person (e.g., 'Processes X' not 'I help you process X')",
            } if pov_violations else {},
        )
    )

    return results


def check_combined_truncation(fm: dict[str, Any]) -> TokenResult:
    desc = str(fm.get("description") or "")
    when = str(fm.get("when_to_use") or "")
    combined = len(desc) + len(when)
    return TokenResult(
        "combined.truncation",
        passed=combined <= COMBINED_MAX,
        severity="high" if combined > COMBINED_MAX else None,
        details={"actual": combined, "limit": COMBINED_MAX},
    )


def check_body_line_count(body_lines: int) -> TokenResult:
    return TokenResult(
        "body.line-count",
        passed=body_lines <= BODY_LINES_MAX,
        severity="medium" if body_lines > BODY_LINES_MAX else None,
        details={"actual": body_lines, "limit": BODY_LINES_MAX},
    )


CODE = re.compile(r"```.*?```|`[^`\n]+`", re.S)
BUNDLED_PATH = re.compile(
    r"(?:(?<=[\s`\"'(=])|(?<=\$\{CLAUDE_SKILL_DIR\}/)|(?<=\./))"
    r"((?:references|examples|scripts|assets)/[\w./-]*\w\.\w+)(?![\w*<{/])"
)


def code_paths(body: str) -> set[str]:
    """Bundled files named inside code spans and fenced blocks; placeholders and globs do not match."""
    return {path for code in CODE.findall(body) for path in BUNDLED_PATH.findall(code)}


def check_references(skill_path: Path, body: str) -> list[TokenResult]:
    """Three checks: references.exist, references.in-code and references.bidirectional."""
    skill_dir = skill_path.parent
    results = []

    # Find markdown links and code-fenced paths pointing to local files
    link_pattern = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
    referenced: set[Path] = set()
    missing: list[str] = []

    for _, target in link_pattern.findall(body):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        target_path = (skill_dir / target).resolve()
        if target_path.exists():
            referenced.add(target_path)
        else:
            # Also try without leading ./
            alt = (skill_dir / target.lstrip("./")).resolve()
            if alt.exists():
                referenced.add(alt)
            else:
                missing.append(target)

    missing_in_code: list[str] = []
    for target in sorted(code_paths(body)):
        target_path = (skill_dir / target).resolve()
        if target_path.exists():
            referenced.add(target_path)
        elif target not in missing:
            missing_in_code.append(target)

    results.append(
        TokenResult(
            "references.exist",
            passed=not missing,
            severity="high" if missing else None,
            details={"missing": missing, "checked": len(referenced) + len(missing)} if missing else {"checked": len(referenced)},
        )
    )

    results.append(
        TokenResult(
            "references.in-code",
            passed=not missing_in_code,
            severity="medium" if missing_in_code else None,
            details={"missing": missing_in_code, "note": "ignore paths that are only illustrative"} if missing_in_code else {},
        )
    )

    # Bidirectional: find files in references/, examples/, scripts/ that body never references
    # Ignore build artifacts and hidden files — they aren't user-authored content.
    IGNORE_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules"}
    IGNORE_SUFFIXES = {".pyc", ".pyo", ".pyd"}
    orphans: list[str] = []
    for subdir in ("references", "examples", "scripts"):
        sub_path = skill_dir / subdir
        if not sub_path.is_dir():
            continue
        for file_path in sub_path.rglob("*"):
            if not file_path.is_file():
                continue
            if any(part in IGNORE_PARTS or part.startswith(".") for part in file_path.parts):
                continue
            if file_path.suffix in IGNORE_SUFFIXES:
                continue
            if file_path.resolve() not in referenced:
                orphans.append(str(file_path.relative_to(skill_dir)))

    results.append(
        TokenResult(
            "references.bidirectional",
            passed=not orphans,
            severity="low" if orphans else None,
            details={"orphans": orphans} if orphans else {},
        )
    )
    return results


def check_tools_declared(fm: dict[str, Any]) -> TokenResult:
    """Verify allowed-tools is well-formed when present. Absence is fine for many skills."""
    tools = fm.get("allowed-tools") or fm.get("allowed_tools")
    if tools is None:
        return TokenResult("tools.declared", passed=True, details={"note": "no allowed-tools field (optional)"})

    valid = isinstance(tools, (str, list))
    return TokenResult(
        "tools.declared",
        passed=valid,
        severity="medium" if not valid else None,
        details={"actual_type": type(tools).__name__} if not valid else {"declared": True},
    )


def lint(skill_path: Path) -> dict[str, Any]:
    fm, body, body_lines = parse_skill_file(skill_path)

    all_results: list[TokenResult] = []
    all_results.extend(check_name(fm))
    all_results.extend(check_description(fm))
    all_results.append(check_combined_truncation(fm))
    all_results.append(check_body_line_count(body_lines))
    all_results.extend(check_references(skill_path, body))
    all_results.append(check_tools_declared(fm))

    summary = {f"{sev}_fails": 0 for sev in SEVERITY_ORDER}
    summary["total_checks"] = len(all_results)

    tokens_dict: dict[str, dict[str, Any]] = {}
    for r in all_results:
        tokens_dict[r.name] = r.to_json()
        if not r.passed and r.severity:
            summary[f"{r.severity}_fails"] += 1

    return {
        "skill_path": str(skill_path),
        "tokens": tokens_dict,
        "summary": summary,
    }


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: lint.py <path-to-SKILL.md>", file=sys.stderr)
        return 2

    skill_path = Path(sys.argv[1]).expanduser().resolve()
    if not skill_path.is_file():
        print(json.dumps({"error": f"file not found: {skill_path}"}))
        return 2

    result = lint(skill_path)
    print(json.dumps(result, indent=2))
    return 1 if result["summary"]["critical_fails"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
