"""When a tune/ PR closes: merged -> its preferences are now rules, delete them; closed unmerged -> the
preferences and absorbed examples go back to the soft lane.

  python -m digest.tune.on_close --pr 17 --merged true
"""
from __future__ import annotations

import argparse

from ..config import ROOT
from .publish import committed_feedback, push_feedback


def apply_close(fbf, pr: int, merged: bool):
    out = fbf.model_copy(deep=True)
    if merged:
        out.preferences = [p for p in out.preferences if p.pr != pr]
    else:
        for p in out.preferences:
            if p.pr == pr:
                p.pr = None
        for e in out.examples:
            if e.absorbed_by_pr == pr:
                e.absorbed_by_pr = None
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--merged", choices=["true", "false"], required=True)
    args = ap.parse_args(argv)
    base = committed_feedback(ROOT, "HEAD")
    ours = apply_close(base, args.pr, args.merged == "true")
    if ours != base:
        push_feedback(ROOT, base, ours, f"feedback: PR #{args.pr} {'merged' if args.merged == 'true' else 'closed'}")


if __name__ == "__main__":
    main()
