import importlib.util
import json
import os
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin" / "skill-quality"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lint = load("lint", PLUGIN / "skills/lint-skill/scripts/lint.py")
ev = load("skill_eval", PLUGIN / "skills/evaluate-skill/scripts/skill_eval.py")


def make_skill(root: Path, body: str = "Do it.", case_front: str = "allowed_tools: [Skill]", name: str = "demo") -> Path:
    skill = root / name
    case = skill / "evals" / "one"
    (case / "graders").mkdir(parents=True)
    (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Does demo work.\n---\n\n{body}\n")
    (case / "prompt.md").write_text(f"---\n{case_front}\n---\n\ndo the thing\n")
    (case / "graders" / "ok.md").write_text("---\ntype: regex\n---\n\nok\n")
    return skill


@pytest.mark.parametrize("body", [
    "Run `scripts/gone.py`.",
    "```bash\npython scripts/gone.py --x\n```",
    '```bash\nuv run "${CLAUDE_SKILL_DIR}/scripts/gone.py"\n```',
    "```bash\n./scripts/gone.py\n```",
])
def test_lint_reports_missing_files_named_in_code(tmp_path, body):
    token = lint.lint(make_skill(tmp_path, body) / "SKILL.md")["tokens"]["references.in-code"]
    assert token["pass"] is False and token["missing"] == ["scripts/gone.py"]


@pytest.mark.parametrize("body", [
    "Run `scripts/<name>.py` or `scripts/*.py`.",
    "Run `other/scripts/gone.py`.",
    "Plain prose about scripts/gone.py.",
])
def test_lint_ignores_placeholders_other_folders_and_prose(tmp_path, body):
    assert lint.lint(make_skill(tmp_path, body) / "SKILL.md")["tokens"]["references.in-code"]["pass"]


def test_lint_accepts_existing_file_named_in_code(tmp_path):
    skill = make_skill(tmp_path, "Run `scripts/here.py`.")
    (skill / "scripts").mkdir()
    (skill / "scripts" / "here.py").write_text("")
    tokens = lint.lint(skill / "SKILL.md")["tokens"]
    assert tokens["references.in-code"]["pass"] and tokens["references.bidirectional"]["pass"]


def run_hook(path: Path) -> str:
    payload = json.dumps({"tool_input": {"file_path": str(path)}})
    proc = subprocess.run(["bash", str(PLUGIN / "hooks/skill-lint.sh")], input=payload, capture_output=True, text=True)
    assert proc.returncode == 0
    return proc.stdout


def test_hook_warns_on_a_bad_skill_and_is_silent_elsewhere(tmp_path):
    skill = make_skill(tmp_path / "skills", "Run `scripts/gone.py`.")
    assert "scripts/gone.py" in json.loads(run_hook(skill / "SKILL.md"))["hookSpecificOutput"]["additionalContext"]
    assert run_hook(make_skill(tmp_path / "skills", name="clean") / "SKILL.md") == ""
    assert run_hook(tmp_path / "README.md") == ""


def test_stage_isolates_the_skill_and_adds_the_line_and_fired_check(tmp_path):
    skill = make_skill(tmp_path)
    expectations = ev.stage(skill, skill, tmp_path / "out", 'Say "hi"')
    prompt = (tmp_path / "out/evals/one/prompt.md").read_text()
    assert 'append_system_prompt: "Say \\"hi\\""' in prompt
    assert "do the thing" in prompt
    assert (tmp_path / "out/evals/one/graders/skill-fired.md").is_file()
    assert not (tmp_path / "out/skills/demo/evals").exists()
    assert not (skill / "evals/one/graders/skill-fired.md").exists()
    assert expectations == {"one": "positive"}


def test_stage_keeps_a_should_not_fire_case(tmp_path):
    skill = make_skill(tmp_path)
    (skill / "evals/one/graders/quiet.md").write_text("---\ntype: tool_used\ntool: Skill\nmin: 0\nmax: 0\n---\n")
    assert ev.stage(skill, skill, tmp_path / "out", None) == {"one": "negative"}
    assert not (tmp_path / "out/evals/one/graders/skill-fired.md").exists()


def test_stage_rejects_a_case_that_cannot_load_skills(tmp_path):
    skill = make_skill(tmp_path, case_front="allowed_tools: [Read]")
    with pytest.raises(ev.EvalError, match="includes Skill"):
        ev.stage(skill, skill, tmp_path / "out", None)


def result(with_scores, without_scores, did_fire=True, error=None, partial=False):
    def runs(scores, with_arm):
        graders = [{"name": "skill-fired", "passed": did_fire, "withOnly": True}] if with_arm else []
        return [{"score": s, "error": error, "graders": graders} for s in scores]
    return {"partial": partial, "costUsd": 0.5, "cases": [
        {"name": "one", "arms": {"with": runs(with_scores, True), "without": runs(without_scores, False)}}]}


@pytest.mark.parametrize("args,expected", [
    (dict(with_scores=[1, 1], without_scores=[0, 1]), "better than the baseline"),
    (dict(with_scores=[0, 0], without_scores=[1, 1]), "worse than the baseline"),
    (dict(with_scores=[.5, .5], without_scores=[.5, .5]), "no measurable gain"),
    (dict(with_scores=[1, 1], without_scores=[1, 1]), "every run is perfect"),
    (dict(with_scores=[1, 1], without_scores=[0, 0], did_fire=False), "never fired"),
    (dict(with_scores=[1, 1], without_scores=[0, 0], error="timeout"), "some runs failed"),
    (dict(with_scores=[1, 1], without_scores=[0, 0], partial=True), "some runs failed"),
])
def test_signal(args, expected):
    assert expected in ev.summarize(result(**args), {"one": "positive"})["signal"]


def test_previous_version_becomes_the_baseline():
    summary = ev.summarize(result([1, 1], [0, 0]), {"one": "positive"}, result([.5, .5], []))
    assert "better than the previous version (+0.50)" in summary["signal"]
    assert summary["costUsd"] == 1.0


def test_summary_lists_the_log_of_every_run():
    current, old = result([1, 0], [0]), result([.5], [])
    current["cases"][0]["arms"]["with"][1]["tracePath"] = "/tmp/e-1/out/trace.jsonl"
    logs = ev.summarize(current, {"one": "positive"}, old)["rows"][0]["logs"]
    assert [(entry["arm"], entry["run"], entry["score"]) for entry in logs] == [
        ("with", 1, 1), ("with", 2, 0), ("without", 1, 0), ("previous", 1, .5)]
    assert [entry["log"] for entry in logs] == [None, "/tmp/e-1/out/trace.jsonl", None, None]


def fake_claude(tmp_path, monkeypatch):
    log = tmp_path / "calls"
    script = tmp_path / "bin" / "claude"
    script.parent.mkdir()
    script.write_text(f"#!/bin/sh\necho \"$CLAUDE_CODE_DISABLE_BUNDLED_SKILLS $@\" >> {log}\n"
                      "while [ $# -gt 0 ]; do [ \"$1\" = --json ] && out=$2; shift; done\n"
                      f"cat > \"$out\" <<'J'\n{json.dumps(result([1, 1], [0, 0]))}\nJ\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{script.parent}:{os.environ['PATH']}")
    return log


def test_run_spends_nothing_without_go(tmp_path, monkeypatch, capsys):
    log = fake_claude(tmp_path, monkeypatch)
    assert ev.main(["run", str(make_skill(tmp_path)), "--model", "a", "--model", "b"]) == 0
    assert "1 cases x 3 runs x 2 arms x 2 model(s) = 12 sessions" in capsys.readouterr().out
    assert not log.exists()


def test_run_with_go_calls_claude_per_model(tmp_path, monkeypatch, capsys):
    log = fake_claude(tmp_path, monkeypatch)
    assert ev.main(["run", str(make_skill(tmp_path)), "--model", "a", "--model", "b", "--allow-tools", "Write", "--go"]) == 0
    calls = log.read_text().splitlines()
    assert len(calls) == 2 and all(c.startswith("1 plugin eval") and "--no-publish" in c and "--keep-temp" in c for c in calls)
    assert "better than the baseline (+1.00)" in capsys.readouterr().out


def test_static_report_lists_problems():
    harness = {"harness_compatibility": {"x": [{"harness": "codex", "status": "not_loaded", "findings": [{"message": "bad yaml"}]}]}}
    lines, clean = ev.read_static(harness, {"finding_groups": [{"category": "PII", "severity": "high", "message": "an email"}]}, ["codex"])
    assert not clean and lines == ["harness codex: not_loaded (required)", "    bad yaml", "personal data [high]: an email"]


def test_static_only_required_harnesses_fail():
    harness = {"harness_compatibility": {"x": [{"harness": "claude-code", "status": "loads"}, {"harness": "codex", "status": "degraded"}]}}
    assert ev.read_static(harness, {"finding_groups": []}, ["claude-code"])[1]
    assert not ev.read_static(harness, {"finding_groups": []}, ["codex"])[1]
    with pytest.raises(ev.EvalError, match="does not cover: agy"):
        ev.read_static(harness, {"finding_groups": []}, ["agy"])


def test_link_formula_never_replaces_a_real_file(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    target = tmp_path / ".beads/formulas/evaluate-skill.formula.toml"
    assert ev.main(["link-formula"]) == 0 and target.resolve() == ev.FORMULA
    assert ev.main(["link-formula"]) == 0
    target.unlink()
    target.write_text("mine")
    assert ev.main(["link-formula"]) == 2 and target.read_text() == "mine"


def test_formula_ends_on_a_human_gate():
    steps = tomllib.loads(ev.FORMULA.read_text())["steps"]
    ids = {s["id"] for s in steps}
    assert all(set(s.get("depends_on", [])) <= ids for s in steps)
    assert steps[-1]["id"] == "verdict" and steps[-1]["gate"]["type"] == "human"


@pytest.mark.parametrize("skill", sorted((PLUGIN / "skills").glob("*/SKILL.md")), ids=lambda p: p.parent.name)
def test_own_skills_have_no_critical_or_high_findings(skill):
    summary = lint.lint(skill)["summary"]
    assert summary["critical_fails"] == summary["high_fails"] == 0
