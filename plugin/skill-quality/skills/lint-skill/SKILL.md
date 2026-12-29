---
name: lint-skill
description: Runs deterministic checks on a SKILL.md (frontmatter, length limits, point of view, missing files) and returns JSON. Use when auditing a skill or before sharing or committing one.
---

# lint-skill

Deterministic lint for Claude Code SKILL.md files. Zero LLM tokens consumed. Runs in under 100ms on a typical skill.

## When to use this skill

Invoke this skill when a SKILL.md needs structural validation — typically as the first pass of a skill review, before any semantic critique. The skill-reviewer agent calls this skill as Step 1 of every review.

Standalone usage: pre-commit gate, CI check, manual audit before publishing a skill.

## What it checks (11 atomic tokens)

Each token is independently verifiable, traceable to official Anthropic skill specifications, and produces a pass/fail with severity.

| Token | Check | Severity |
|---|---|---|
| `name.exists` | `name` field present in frontmatter | Critical |
| `name.format` | lowercase + digits + hyphens, ≤64 chars, no reserved words ("anthropic", "claude") | Critical |
| `description.exists` | `description` field present | Critical |
| `description.length` | ≤1024 chars (official limit) | Critical |
| `description.pov` | third-person construction (no "I"/"you" as subject) | Critical |
| `combined.truncation` | description + when_to_use ≤1536 chars (system prompt cap) | High |
| `body.line-count` | SKILL.md body ≤500 lines (official structural target) | Medium |
| `references.exist` | files linked in the body exist on disk | High |
| `references.in-code` | files under `references/`, `examples/`, `scripts/` or `assets/` named in code exist on disk; may flag a path that is only illustrative | Medium |
| `references.bidirectional` | no orphaned files in references/ (files exist but body never references them) | Low |
| `tools.declared` | tools used by skill are declared in `allowed-tools` (when present) | Medium |

## How to invoke

Run the bundled `scripts/lint.py` script with the path to a SKILL.md:

```bash
uv run "${CLAUDE_SKILL_DIR}/scripts/lint.py" <path-to-SKILL.md>
```

The script is PEP 723 compliant — `uv` handles dependencies automatically.

## Output schema

JSON to stdout:

```json
{
  "skill_path": "/path/to/example/SKILL.md",
  "tokens": {
    "name.exists": {"pass": true},
    "name.format": {"pass": true},
    "description.exists": {"pass": true},
    "description.length": {"pass": false, "actual": 1180, "limit": 1024, "severity": "critical", "location": "frontmatter:description"},
    "description.pov": {"pass": true},
    "combined.truncation": {"pass": true, "actual": 950, "limit": 1536},
    "body.line-count": {"pass": true, "actual": 142, "limit": 500},
    "references.exist": {"pass": true, "checked": 3},
    "references.in-code": {"pass": true},
    "references.bidirectional": {"pass": false, "severity": "low", "orphans": ["references/old-guide.md"]},
    "tools.declared": {"pass": true}
  },
  "summary": {
    "critical_fails": 1,
    "high_fails": 0,
    "medium_fails": 0,
    "low_fails": 1,
    "total_checks": 11
  }
}
```

Exit code: `0` if no critical fails, `1` if any critical fails (so the script can be wired into pre-commit hooks).

## What it deliberately does NOT check

- **Trigger phrase effectiveness** — semantic, not syntactic. Belongs to the skill-reviewer agent's Pass 2.
- **Body content quality** — whether instructions teach the model effectively. Pass 2 territory.
- **Example coverage / instructiveness** — semantic judgment.
- **Eval-readiness** — requires reading and reasoning about the skill's purpose.

The split is intentional: cheap deterministic checks here, expensive semantic critique in the agent.

## Token rationale

Every token is anchored in official Anthropic documentation:

- `name`/`description` constraints: [code.claude.com/docs/en/skills.md](https://code.claude.com/docs/en/skills.md)
- POV rule: [Agent Skills Best Practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices.md) — "Always write in third person"
- 1024-char description limit and 1536-char combined cap: official skill spec
- 500-line body target: official, structural rationale (one-level-deep references)

No fabricated word counts. No invented terminology.
