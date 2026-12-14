"""Deterministic gate after the Claude step of the feedback workflow.

  python -m digest.tune.publish --issue N               route Claude's edits (data -> main, rules -> PR)
  python -m digest.tune.publish --issue N --failed WHY  comment that it will be retried; no label

Edits outside the allowlist are reverted. Data (config/feedback.yaml) is merged onto the latest main entry by
entry, so concurrent runs never clobber each other. Rule files go to branch tune/issue-N and a PR; never merged here.
"""
from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
from pathlib import Path

from pydantic import ValidationError
from yaml import YAMLError

from .. import feedback as fb
from ..config import ROOT

DATA = "config/feedback.yaml"
RULES = ["prompts/*.md", "config/sources.yaml", "config/watchlist.yaml", "config/keywords.yaml",
         "config/settings.yaml"]
SCRATCH = "out/tune/*"  # replay report + PR body; never committed
PUSH_ATTEMPTS = 3


class GateError(Exception):
    pass


def git(root: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if check and r.returncode:
        raise GateError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def gh(*args: str) -> str:
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode:  # a GateError, so main() still posts the retry comment
        raise GateError(f"gh {' '.join(args[:2])}: {r.stderr.strip()}")
    return r.stdout


def run_tests(root: Path) -> tuple[bool, str]:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr)[-1500:]


def comment(issue: int, text: str) -> None:
    gh("issue", "comment", str(issue), "--body", text)


def is_rule(path: str) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in RULES)


def changed_files(root: Path) -> list[tuple[str, bool]]:
    """(path, tracked) for every modified, deleted or untracked file."""
    out = []
    for entry in git(root, "status", "--porcelain=v1", "-uall", "-z").split("\0"):
        if entry:
            out.append((entry[3:], not entry.startswith("??")))
    return out


def revert(root: Path, path: str, tracked: bool) -> None:
    if tracked:
        git(root, "checkout", "HEAD", "--", path)
    else:
        (root / path).unlink(missing_ok=True)


def committed_feedback(root: Path, ref: str) -> fb.FeedbackFile:
    r = subprocess.run(["git", "show", f"{ref}:{DATA}"], cwd=root, capture_output=True, text=True)
    return fb.parse(r.stdout) if r.returncode == 0 else fb.FeedbackFile()


def push_feedback(root: Path, base: fb.FeedbackFile, ours: fb.FeedbackFile, message: str) -> None:
    """Apply (base -> ours) onto the latest origin/main and push; on a race, refetch and redo."""
    for _ in range(PUSH_ATTEMPTS):
        git(root, "fetch", "--quiet", "origin", "main")
        merged = fb.merge3(base, ours, committed_feedback(root, "origin/main"))
        (root / DATA).unlink(missing_ok=True)  # held in memory; must not block the checkout
        git(root, "checkout", "--quiet", "-f", "-B", "main", "origin/main")
        (root / DATA).parent.mkdir(parents=True, exist_ok=True)
        (root / DATA).write_text(fb.dump(merged))
        git(root, "add", DATA)
        if not git(root, "diff", "--cached", "--name-only").strip():
            return
        git(root, "commit", "--quiet", "-m", message)
        if subprocess.run(["git", "push", "--quiet", "origin", "main"], cwd=root, capture_output=True).returncode == 0:
            return
    raise GateError(f"could not push {DATA} after {PUSH_ATTEMPTS} attempts")


def resolve_pending(ours: fb.FeedbackFile, pr: int | None) -> None:
    for p in ours.preferences:
        if p.pr == "pending":
            p.pr = pr
    for e in ours.examples:
        if e.absorbed_by_pr == "pending":
            e.absorbed_by_pr = pr


def open_pr(root: Path, issue: int, rules: list[str]) -> int:
    branch = f"tune/issue-{issue}"
    git(root, "checkout", "--quiet", "-B", branch)
    git(root, "add", "--", *rules)
    git(root, "commit", "--quiet", "-m", f"tune: rule changes from feedback #{issue}")
    git(root, "push", "--quiet", "--force", "origin", branch)
    body = root / "out" / "tune" / "pr_body.md"
    if not body.exists():
        body.parent.mkdir(parents=True, exist_ok=True)
        body.write_text(f"Rule changes proposed from reader feedback.\n\nCloses #{issue}\n")
    try:  # a retried run may find its PR already open
        return int(gh("pr", "view", branch, "--json", "number,state", "-q", 'select(.state=="OPEN") | .number'))
    except (GateError, ValueError):
        pass
    gh("pr", "create", "--base", "main", "--head", branch, "--title", f"Tune from feedback #{issue}",
       "--body-file", str(body))
    return int(gh("pr", "view", branch, "--json", "number", "-q", ".number"))


def fail(issue: int, reason: str) -> int:
    comment(issue, f"Couldn't process this feedback; it will be retried in the next daily sweep. Reason: {reason}")
    return 1


def publish(root: Path, issue: int) -> int:
    notes = []
    data_changed, rules = False, []
    for path, tracked in changed_files(root):
        if fnmatch.fnmatch(path, SCRATCH):
            continue
        if path == DATA:
            data_changed = True
        elif is_rule(path):
            rules.append(path)
        else:
            revert(root, path, tracked)
            notes.append(f"reverted out-of-scope change: `{path}`")

    base = committed_feedback(root, "HEAD")
    ours = base
    if data_changed:
        try:
            ours = fb.read(root / DATA)
        except (YAMLError, ValidationError) as e:
            revert(root, DATA, True)
            notes.append(f"reverted `{DATA}`: invalid ({str(e).splitlines()[0]})")
            data_changed = False
    if notes:
        comment(issue, "Feedback gate:\n" + "\n".join(f"- {n}" for n in notes))
    if not data_changed and not rules:
        return fail(issue, "no allowed file was changed")

    ok, output = run_tests(root)
    if not ok:
        return fail(issue, f"tests failed after the edits:\n```\n{output}\n```")

    pr = open_pr(root, issue, rules) if rules else None
    ours = ours.model_copy(deep=True)
    resolve_pending(ours, pr)
    if ours != base:
        push_feedback(root, base, ours, f"feedback: #{issue}")
    gh("issue", "edit", str(issue), "--add-label", "processed")
    if pr:
        comment(issue, f"Proposed rule changes in #{pr} (not merged automatically).")
    return 0


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--issue", type=int, required=True)
    ap.add_argument("--failed", help="the Claude step failed; record why and leave the issue for the next sweep")
    args = ap.parse_args(argv)
    try:
        sys.exit(fail(args.issue, args.failed) if args.failed else publish(ROOT, args.issue))
    except GateError as e:
        sys.exit(fail(args.issue, str(e)))


if __name__ == "__main__":
    main()
