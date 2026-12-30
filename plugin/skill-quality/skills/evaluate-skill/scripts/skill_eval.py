#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Evaluate an agent skill.

    skill_eval.py static <skill-dir>        does it load in each harness, and does it hold personal data
    skill_eval.py run <skill-dir> [...]     test it with and without the skill; prints a plan unless --go is given
    skill_eval.py link-formula              make the evaluate-skill beads formula available to every project

`run` drives the installed `claude plugin eval`, so it uses that login and counts against its plan limits.
Cases live in <skill-dir>/evals/<case>/ as prompt.md plus graders/*.md.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SKILLEVALUATOR = ["uvx", "--python", "3.13", "skillevaluator==1.5.0"]
FORMULA = Path(__file__).resolve().parents[3] / "formulas" / "evaluate-skill.formula.toml"
IGNORED = shutil.ignore_patterns("evals", ".DS_Store", "__pycache__", ".git", ".claude-plugin")
MEANINGFUL_DELTA = 0.05


class EvalError(Exception):
    pass


def skill_name(skill: Path) -> str:
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    front = re.match(r"---\n(.*?)\n---", text, re.S)
    named = re.search(r"^name:\s*[\"']?([a-z0-9-]+)", front.group(1), re.M) if front else None
    return named.group(1) if named else skill.name


def find_cases(skill: Path) -> list[Path]:
    return sorted(p.parent for p in (skill / "evals").rglob("prompt.md") if "results" not in p.parts)


def split_prompt(text: str, where: Path) -> tuple[str, str]:
    match = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not match:
        raise EvalError(f"{where}: prompt.md needs frontmatter")
    return match.group(1), match.group(2)


def skill_grader(case: Path) -> str | None:
    """'negative' when the case expects the skill not to fire, 'positive' when it expects it to, None without one."""
    for grader in (case / "graders").glob("*.md"):
        text = grader.read_text(encoding="utf-8")
        if re.search(r"^tool:\s*[\"']?Skill\b", text, re.M):
            return "negative" if re.search(r"^max:\s*0\s*$", text, re.M) else "positive"
    return None


def stage(skill: Path, cases_from: Path, dest: Path, line: str | None) -> dict[str, str]:
    """Build a one-skill plugin with the cases; return each case name with whether it expects the skill to fire."""
    name = skill_name(skill)
    shutil.copytree(skill, dest / "skills" / name, ignore=IGNORED)
    (dest / ".claude-plugin").mkdir()
    manifest = {"name": f"{name}-under-test", "version": "0.0.1", "description": f"{name} under evaluation"}
    (dest / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    shutil.copytree(cases_from / "evals", dest / "evals", ignore=shutil.ignore_patterns("results", ".DS_Store"))

    expectations = {}
    for case in find_cases(dest):
        prompt = case / "prompt.md"
        front, body = split_prompt(prompt.read_text(encoding="utf-8"), case)
        if not re.search(r"^allowed_tools:.*\bSkill\b", front, re.M):
            raise EvalError(f"{case.name}: allowed_tools must be a one-line list that includes Skill")
        if line:
            if re.search(r"^append_system_prompt:", front, re.M):
                raise EvalError(f"{case.name}: --line cannot be combined with its own append_system_prompt")
            front += f"\nappend_system_prompt: {json.dumps(line, ensure_ascii=False)}"
            prompt.write_text(f"---\n{front}\n---\n{body}", encoding="utf-8")
        expected = skill_grader(case)
        if expected is None:
            (case / "graders").mkdir(exist_ok=True)
            (case / "graders" / "skill-fired.md").write_text(
                f"---\ntype: tool_used\ntool: Skill\ninput_match: '{name}'\n---\n", encoding="utf-8")
            expected = "positive"
        named = re.search(r"^name:\s*[\"']?([^\"'\n]+)", front, re.M)
        expectations[named.group(1).strip() if named else case.name] = expected
    return expectations


def claude_eval(plugin: Path, out: Path, model: str | None, runs: int, jobs: int, tools: list[str], ablation: str) -> dict:
    out.mkdir(parents=True)
    result = out / "result.json"
    cmd = ["claude", "plugin", "eval", str(plugin), "--runs", str(runs), "-j", str(jobs), "--ablation", ablation,
           "--trust-plugin", "--no-publish", "--keep-temp", "--threshold", "0", "--output-dir", str(out), "--json", str(result)]
    if model:
        cmd += ["--model", model]
    if tools:
        cmd += ["--allow-tools", *tools]
    env = os.environ | {"CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1"}
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, cwd=out)
    (out / "eval.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
    if not result.is_file():
        raise EvalError(f"claude plugin eval wrote no result (exit {proc.returncode}); see {out / 'eval.log'}\n"
                        + (proc.stdout + proc.stderr)[-800:])
    return json.loads(result.read_text(encoding="utf-8"))


def fired(runs: list[dict]) -> int:
    """Runs in which the skill was invoked, read from the unscored Skill graders."""
    return sum(any(g["passed"] and g.get("withOnly") for g in r["graders"]) for r in runs)


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summarize(result: dict, expectations: dict[str, str], previous: dict | None = None) -> dict:
    old = {c["name"]: c for c in (previous or {}).get("cases", [])}
    rows, errors = [], 0
    for case in result["cases"]:
        arms = case["arms"]
        with_runs, base_runs = arms["with"], arms.get("without") or []
        old_runs = old.get(case["name"], {}).get("arms", {}).get("with") or []
        errors += sum(bool(r.get("error")) for r in with_runs + base_runs + old_runs)
        rows.append({
            "case": case["name"],
            "expects": expectations.get(case["name"], "positive"),
            "with": mean([r["score"] for r in with_runs]),
            "without": mean([r["score"] for r in base_runs]),
            "previous": mean([r["score"] for r in old_runs]),
            "fired": fired(with_runs),
            "runs": len(with_runs),
            "logs": [{"arm": arm, "run": number, "score": r["score"], "log": r.get("tracePath")}
                     for arm, arm_runs in (("with", with_runs), ("without", base_runs), ("previous", old_runs))
                     for number, r in enumerate(arm_runs, 1)],
        })
    incomplete = result.get("partial") or (previous or {}).get("partial") or errors > 0
    return {"rows": rows, "errors": errors, "signal": signal(rows, bool(incomplete)),
            "costUsd": round(result.get("costUsd", 0) + (previous or {}).get("costUsd", 0), 2)}


def signal(rows: list[dict], incomplete: bool) -> str:
    if incomplete or not rows:
        return "inconclusive: some runs failed or are missing"
    positive = [r for r in rows if r["expects"] == "positive"]
    if positive and not any(r["fired"] for r in positive):
        return "never fired: fix the description before judging the content"
    with_score = mean([r["with"] for r in rows])
    baseline = "previous" if rows[0]["previous"] is not None else "without"
    base_score = mean([r[baseline] for r in rows if r[baseline] is not None])
    if base_score is None:
        return "inconclusive: no baseline"
    label = "the previous version" if baseline == "previous" else "the baseline"
    if min(with_score, base_score) > 0.999:
        return "inconclusive: every run is perfect, write harder requests"
    delta = with_score - base_score
    if delta > MEANINGFUL_DELTA:
        return f"better than {label} ({delta:+.2f})"
    if delta < -MEANINGFUL_DELTA:
        return f"worse than {label} ({delta:+.2f})"
    return f"no measurable gain over {label} ({delta:+.2f})"


def table(model: str, summary: dict) -> str:
    def cell(value: float | None) -> str:
        return "-" if value is None else f"{value:.2f}"

    lines = [f"\nModel: {model}", "| Case | With | Without | Previous | Fired |", "|---|---|---|---|---|"]
    for r in summary["rows"]:
        note = " (should not)" if r["expects"] == "negative" else ""
        shown = "-" if r["expects"] == "negative" else f"{r['fired']}/{r['runs']}"
        lines.append(f"| {r['case']}{note} | {cell(r['with'])} | {cell(r['without'])} | {cell(r['previous'])} | {shown} |")
    lines.append(f"Signal: {summary['signal']}. List-price estimate: ${summary['costUsd']:.2f}")
    return "\n".join(lines)


def cmd_run(args: argparse.Namespace) -> int:
    skill = args.skill.expanduser().resolve()
    cases = find_cases(skill)
    if not cases:
        raise EvalError(f"no cases under {skill / 'evals'}; write 3-5 first")
    previous = args.previous.expanduser().resolve() if args.previous else None
    models = args.model or [None]
    arms = 3 if previous else 2
    sessions = len(cases) * args.runs * arms * len(models)
    print(f"Plan: {len(cases)} cases x {args.runs} runs x {arms} arms x {len(models)} model(s) = {sessions} sessions, "
          "plus judge calls for llm graders")

    work = Path(tempfile.mkdtemp(prefix="skill-eval-"))
    expectations = stage(skill, skill, work / "current", args.line)
    if previous:
        stage(previous, skill, work / "previous", args.line)
    if not args.go:
        shutil.rmtree(work)
        print("Cases are valid. Nothing ran: add --go to spend these sessions.")
        return 0

    report = {"skill": skill_name(skill), "line": args.line, "previous": str(previous) if previous else None, "models": {}}
    for model in models:
        label = model or "default"
        out = work / "results" / re.sub(r"[^\w.-]", "-", label)
        current = claude_eval(work / "current", out / "current", model, args.runs, args.jobs, args.allow_tools, "with-without")
        old = claude_eval(work / "previous", out / "previous", model, args.runs, args.jobs, args.allow_tools, "none") if previous else None
        report["models"][label] = summarize(current, expectations, old)
        print(table(label, report["models"][label]), flush=True)
    path = work / "summary.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSummary, with the path of each run's log: {path}")
    return 0


def read_static(harness: dict, pii: dict, required: list[str]) -> tuple[list[str], bool]:
    lines, clean = [], True
    entries = [e for group in harness["harness_compatibility"].values() for e in group]
    if not entries:
        raise EvalError("harness-check returned no harness entries")
    absent = set(required) - {e["harness"] for e in entries}
    if absent:
        raise EvalError(f"harness-check does not cover: {', '.join(sorted(absent))}")
    for entry in sorted(entries, key=lambda e: e["harness"]):
        must_load = entry["harness"] in required
        lines.append(f"harness {entry['harness']}: {entry['status']}" + (" (required)" if must_load else ""))
        if entry["status"] != "loads":
            clean = clean and not must_load
            lines += [f"    {f.get('message')}" for f in entry.get("findings") or []]
    findings = [f for f in pii["finding_groups"] if f.get("category") == "PII"]
    for f in findings:
        clean = False
        lines.append(f"personal data [{f['severity']}]: {f['message']}")
    if not findings:
        lines.append("personal data: none found")
    return lines, clean


def cmd_static(args: argparse.Namespace) -> int:
    skill = args.skill.expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix="skill-static-") as tmp:
        root = Path(tmp)
        copy = root / skill_name(skill)
        shutil.copytree(skill, copy, ignore=shutil.ignore_patterns(".DS_Store", "__pycache__", ".git"))
        harness_json, pii_dir = root / "harness.json", root / "pii"
        jobs = [
            subprocess.Popen([*SKILLEVALUATOR, *tail], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for tail in (["harness-check", str(copy), "--json", str(harness_json)],
                         ["validate", str(copy), "--tiers", "1", "--checks", "pii", "-r", "json", "-o", str(pii_dir)])
        ]
        outputs = [job.communicate()[0] for job in jobs]
        reports = list(pii_dir.glob("*.json"))
        if not harness_json.is_file() or len(reports) != 1:
            raise EvalError("skillevaluator wrote no report\n" + "\n".join(o[-600:] for o in outputs))
        lines, clean = read_static(json.loads(harness_json.read_text()), json.loads(reports[0].read_text()),
                                   args.harness or ["claude-code"])
    print("\n".join(lines))
    return 0 if clean else 1


def cmd_link_formula(args: argparse.Namespace) -> int:
    target = Path.home() / ".beads" / "formulas" / FORMULA.name
    if target.exists() and not target.is_symlink():
        raise EvalError(f"{target} is a real file; not replacing it")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    target.symlink_to(FORMULA)
    print(f"{target} -> {FORMULA}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    static = commands.add_parser("static")
    static.add_argument("skill", type=Path)
    static.add_argument("--harness", action="append", help="harness that must load the skill; repeatable, default claude-code")
    static.set_defaults(func=cmd_static)
    run = commands.add_parser("run")
    run.add_argument("skill", type=Path)
    against = run.add_mutually_exclusive_group()
    against.add_argument("--line", help="CLAUDE.md line given to both arms: the skill must beat it")
    against.add_argument("--previous", type=Path, help="folder with the old version, run on the same cases")
    run.add_argument("--model", action="append", help="model under test; repeat to compare models")
    run.add_argument("--runs", type=int, default=3)
    run.add_argument("--jobs", type=int, default=6)
    run.add_argument("--allow-tools", nargs="+", default=[], help="tools the cases may use, such as Write Edit")
    run.add_argument("--go", action="store_true", help="run the plan; without it nothing is spent")
    run.set_defaults(func=cmd_run)
    commands.add_parser("link-formula").set_defaults(func=cmd_link_formula)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (EvalError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
