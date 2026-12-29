#!/usr/bin/env bash
# PostToolUse/Edit|Write — lint a SKILL.md right after it is edited.
# Warns only: emits additionalContext and always exits 0. Never blocks.
set -uo pipefail

DESCRIPTION_TARGET=200

input=$(cat)

# Cheap pre-filter: skip the JSON parse entirely for the common case.
case "$input" in
  *SKILL.md*) ;;
  *) exit 0 ;;
esac

file=$(printf '%s' "$input" | jq -r '.tool_input.file_path // empty' 2>/dev/null) || exit 0

# Synced and installed plugin skills are maintained elsewhere.
case "$file" in
  */skills/synced/* | */.claude/plugins/* | */node_modules/*) exit 0 ;;
  */skills/*/SKILL.md) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0

lint="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/skills/lint-skill/scripts/lint.py"
[ -f "$lint" ] || exit 0

# lint.py exits 1 on critical findings but still prints its JSON.
report=$(uv run --quiet "$lint" "$file" 2>/dev/null)

notes=$(printf '%s' "$report" | jq -r --argjson target "$DESCRIPTION_TARGET" '
  .tokens
  | (to_entries[]
      | select(.value.pass == false and .value.severity != "low")
      | "[\(.value.severity)] \(.key): \(.value | del(.pass, .severity, .location) | tojson | .[0:300])"),
    ((."combined.truncation".actual // 0)
      | select(. > $target)
      | "[advice] description is \(.) characters; aim for \($target) or fewer, purpose first, then when to use it")
' 2>/dev/null) || exit 0
[ -n "$notes" ] || exit 0

printf '%s' "$notes" \
  | jq -Rs --arg file "$file" '{hookSpecificOutput:{hookEventName:"PostToolUse",additionalContext:("skill lint — " + $file + "\n" + .)}}'
exit 0
