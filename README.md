# skill-quality

A Claude Code plugin that creates, lints, reviews and evaluates agent skills. The evaluation answers one question: does this skill still make results better than no skill, or than one line in `CLAUDE.md`?

It calls your installed `claude` command, so tests use your own Claude Code login and count against your plan's limits. No API key is needed.

## Install

```bash
claude plugin marketplace add jisequilla/skill-quality
claude plugin install skill-quality@j3r3-skill-quality
```

Needs [uv](https://docs.astral.sh/uv/), `jq`, and a Claude Code version with `claude plugin eval`. [beads](https://github.com/gastownhall/beads) is optional.

## What is in it

| Piece | Job |
|---|---|
| `create-skill` | Takes a skill from requirements to a tested `SKILL.md` |
| `lint-skill` | Deterministic checks, returned as JSON |
| `evaluate-skill` | The recipe: what to run and when, ending in keep, fix, trim or retire |
| `skill-reviewer` agent | Semantic critique of the description and the content |
| Lint hook | Lints a `SKILL.md` after each edit; warns, never blocks |
| `evaluate-skill` formula | The recipe as a beads molecule that waits for your verdict |

## Evaluate a skill

Ask Claude to evaluate it, or run the script yourself:

```bash
S=plugin/skill-quality/skills/evaluate-skill/scripts/skill_eval.py
uv run $S static ~/.claude/skills/my-skill
uv run $S run ~/.claude/skills/my-skill --model opus
```

`run` prints how many sessions it would use and stops. Add `--go` to run them.

The portability and personal-data scans come from [NVIDIA SkillEvaluator](https://github.com/NVIDIA/SkillEvaluator), fetched with `uvx` at a pinned version.

## Develop

`just test`, `just validate` and `just static` check the repo. None of them spends Claude usage.
