# skill-quality: `just` lists the recipes.

plugin := "plugin/skill-quality"
eval := plugin / "skills/evaluate-skill/scripts/skill_eval.py"

[private]
default:
    @just --list

# Unit tests; spends no Claude usage
test:
    uv run -q --with pytest --with pyyaml pytest -q tests

# Manifest checks by Claude Code
validate:
    claude plugin validate . --strict
    claude plugin validate {{plugin}} --strict

# Portability and personal-data scan of this plugin's own skills
static:
    #!/usr/bin/env bash
    status=0; pids=()
    for skill in {{plugin}}/skills/*/; do uv run -q {{eval}} static "$skill" > "/tmp/static-$(basename "$skill").log" 2>&1 & pids+=($!); done
    for pid in "${pids[@]}"; do wait "$pid" || status=1; done
    for skill in {{plugin}}/skills/*/; do echo "== $(basename "$skill")"; cat "/tmp/static-$(basename "$skill").log"; done
    exit $status
