# skill-quality

A Claude Code plugin and its marketplace. The plugin lives in `plugin/skill-quality/`.

- Run `just test`, `just validate` and `just static` before a commit. None spends Claude usage.
- `skill_eval.py run --go` does. Show the printed plan and get approval first.
- The repo is public. Keep personal data, client names and internal paths out of skills, cases and commits.
- Refer to bundled files through `${CLAUDE_SKILL_DIR}` or `${CLAUDE_PLUGIN_ROOT}`; the install path changes with each version.
- Scripts are single files with a PEP 723 header, run with uv.
- Test prompts in `evals/` stay free of Claude-only wording, so another harness can reuse them.
- release-please sets the version and the changelog from commit messages on `main`; never edit either by hand. Squash titles follow Conventional Commits: `fix:` and `feat:` make a release, `docs:`, `test:`, `ci:` and `chore:` don't.
