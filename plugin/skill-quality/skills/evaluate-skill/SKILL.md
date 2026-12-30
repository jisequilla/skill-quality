---
name: evaluate-skill
description: Tests whether a skill earns its place and recommends keep, fix, trim or retire. Use after creating or changing a skill, when a new model ships, or when asked if a skill is still useful.
---

# Evaluate a skill

Decide with evidence whether a skill makes results better. `${CLAUDE_SKILL_DIR}/scripts/skill_eval.py` does the running; this skill covers the judgment around it.

## How much to run

| Situation | Steps |
|---|---|
| Small edit | 1 |
| New skill or big change | 1 to 6 |
| New model | 5 and 6, on the existing cases |
| The skill does not trigger | Check the listing budget with `/skill-doctor` first, then the description, then 5 |

## Steps

1. **Lint.** Run the `lint-skill` skill. Fix critical and high findings.
2. **Static checks.** `uv run "${CLAUDE_SKILL_DIR}/scripts/skill_eval.py" static <skill-dir>` reports whether Claude Code, Codex and other harnesses load the skill, and any personal data in it. Only Claude Code must load it by default; add `--harness codex` for a skill shared with Codex. Fix personal data before the skill goes to a public repo.
3. **Review.** Run the `skill-reviewer` agent.
4. **Cases.** Write 3 to 5 in `<skill-dir>/evals/`, or reuse the ones there.
5. **Test.** Run the plan, tell the user the session count, and add `--go` only after they approve it:
   ```bash
   uv run "${CLAUDE_SKILL_DIR}/scripts/skill_eval.py" run <skill-dir> --model opus --allow-tools Write
   ```
   - `--line "<text>"` gives both arms the one CLAUDE.md line that could replace the skill. Use it before keeping any skill whose content is mostly conventions.
   - `--previous <old-skill-dir>` runs the old version on the same cases. Use it for a rewrite.
   - Repeat `--model` to compare models.
6. **Verdict.** Show the table and recommend one. The user decides.

| Signal | Recommend |
|---|---|
| Better than the baseline | Keep |
| Never fired | Fix the description, then test again |
| No measurable gain | Trim it, or replace it with one line and retire it |
| Worse | Fix or retire |
| Inconclusive | Harder requests or more runs, no verdict yet |

Three runs per case is a small sample, so say how many runs the verdict rests on.

Before the verdict, read the logs, because a score doesn't say why a run passed or failed. `summary.json`, whose path the script prints, lists the log of each run by case and arm. The logs are in temporary folders, so read them right after the test. Read:

- every failing run, when the difference is small
- at least one passing run per case, from the arm with the skill. Check that it passed because of what the case tests, and not because the request or the setup gave the answer away or the model worked around a failed command.

A case that passes for the wrong reason counts for nothing: fix it and test it again before the verdict. Say which runs you read.

Each log sits in the kept folder of its run, `/private/tmp/e-<id>` on macOS, beside the user's account details (name, email, account ids) and a `sealed` folder that the eval tool locks. Read only the log, leave `sealed` closed, and never share or commit the folder. When you are done, tell the user which folders are left, so that they can delete them.

## Writing a case

```
evals/<case>/
├── prompt.md
└── graders/<check>.md
```

`prompt.md` is a request as a person would type it. It never names the skill. The run starts in an empty folder, so the request carries whatever it needs.

```markdown
---
max_turns: 15
allowed_tools: [Read, Glob, Grep, Skill, Write]
---

i need a small python script yaml-keys.py here that prints the top level keys of a yaml file
```

A grader checks the result rather than whether it follows the skill's own format, which the baseline cannot know:

```markdown
---
type: regex
target: { source: file, path: yaml-keys.py }
---

safe_load
```

The script adds a check that the skill fired. For a request the skill should ignore, add a grader with `type: tool_used`, `tool: Skill`, `min: 0` and `max: 0`.

Test runs have no MCP servers, logins, vault or other skills. When a skill depends on those, skip step 5 and say so.

## Tracking it with beads

In a project with a beads database, a full evaluation can be tracked as a molecule:

```bash
uv run "${CLAUDE_SKILL_DIR}/scripts/skill_eval.py" link-formula   # once per plugin version
bd mol pour evaluate-skill --var skill=<skill-dir>
```

The verdict step waits for the user.
