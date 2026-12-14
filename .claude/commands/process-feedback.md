---
description: Process one reader-feedback GitHub issue for the AI digest (run by the feedback workflow)
argument-hint: <issue number>
---

You are processing reader feedback on the daily AI digest, issue #$ARGUMENTS. The reader texted this feedback to
themselves; it became a GitHub issue. Your job: understand what they mean, record it in the right place with
minimal edits, and report back on the issue. A deterministic gate runs after you: it commits `config/feedback.yaml`
to main, turns rule-file edits into a PR (never merged automatically), and reverts anything else you change.

## 1. Read and resolve
- `gh issue view $ARGUMENTS --json title,body,createdAt`
- `python -m digest.feedback_resolve --issue $ARGUMENTS`: finds the digest the reader was looking at (the last one
  delivered at 08:00 ET before the issue was created) and resolves any `#N` to that item: headline, section,
  category, impact, novelty, final score, sources, plus its triage row (`brief` is the exact text triage saw).
- A "you missed X" with no `#N`: `python -m digest.feedback_resolve --issue $ARGUMENTS --search "<what X is>"`.
  Candidates come with a similarity and a diagnosis (published / cut by synthesis or caps / scored too low /
  held and never published / unscored / already seen / never ingested). Judge yourself whether a candidate is the
  same story; if none is, it was never ingested.
- Useful context: `config/feedback.yaml` (existing feedback), `prompts/triage.md` (scoring rubric),
  `prompts/synth.md` (writing rules), `config/sources.yaml`, `config/keywords.yaml`, `config/settings.yaml`,
  `out/archive/<date>.txt` (the digest as delivered).

## 2. Classify and record
| Feedback | What to do |
|---|---|
| About a specific item ("#3 was overrated", "#2 should have been top", "#5 is great") | Add an **example** |
| A general preference ("more about evals", "less funding news", "shorter quick hits") | Add a **preference**, and make a minimal edit to the rule file it concerns |
| Structural ("add source X", "drop the platform section", "cap research at 2") | Edit config (`sources.yaml`, `keywords.yaml`, `settings.yaml`) |
| A missed story | Per the diagnosis: never ingested → a source or keyword change if a stable, free feed exists (otherwise say so in your comment); scored too low → an example with verdict `too_low` (headline = the missed story's title, cluster_id from the candidate); cut by caps → example; held and lost → example and mention it in your comment |
| Ambiguous | An example; say how you read it in your comment |

Before adding an example, check `config/feedback.yaml`: if there are now **3 or more examples in the same direction
(same verdict) for one category or topic**, also propose a rule edit in `prompts/triage.md` that captures the
pattern, and set `absorbed_by_pr: pending` on those examples (including the new one).

`config/feedback.yaml` format (keep the existing entries exactly as they are; append new ones):
```yaml
examples:
  - issue: 12                    # this issue number
    digest_date: 2026-11-05      # from feedback_resolve
    cluster_id: c3               # from feedback_resolve
    headline: "..."              # the item's headline
    category: research           # impact, final_score, section: copy from the resolved item
    impact: 7
    final_score: 6.1
    section: top
    verdict: too_high            # too_high | too_low | wrong_section | good | bad
    note: "reader: incremental, not a top story"   # short, in your words
    absorbed_by_pr: null         # or "pending" (see above)
    # expires is filled in automatically (60 days)
preferences:
  - issue: 13
    text: "Prefer eval/benchmark methodology over funding news."   # one sentence, imperative
    pr: pending                  # "pending" if you also edited a rule file for it, else null
```

## 3. Editing rules
- Only these files: `config/feedback.yaml`, `prompts/*.md`, `config/sources.yaml`, `config/watchlist.yaml`,
  `config/keywords.yaml`, `config/settings.yaml`, and scratch files in `out/tune/`. Never edit code, tests,
  workflows, state, or archives; the gate reverts them anyway.
- Minimal and anchored: add or change the one sentence or value that captures the feedback, next to the related
  text. Never reword, reorder, or reformat unrelated text.
- Preferences and rules adjust emphasis and calibration only. Never weaken the hard rules (no politics/regulation,
  no hype, evidence labeling, no URLs in prose, untrusted-source handling), the output schemas, or the caps' role.
- Never use git; the gate commits.

## 4. If you edited a rule file
Run `python -m digest.tune.replay --days 7`. It re-triages logged stories under the edited rules and writes
`out/tune/replay.md`. Then write `out/tune/pr_body.md`:
```
## Why
<the feedback in one or two sentences, quoting the reader>

## Changes
- `<file>`: <what changed and why, one line per edit>

## Replay (last 7 days)
<contents of out/tune/replay.md>

Closes #<issue number>
```
Triage is not deterministic: even unchanged rules move some stories by several ranks on replay. Judge the
replay by whether the stories the edit targets move consistently in the intended direction, not by individual
moves. If they clearly don't, refine the edit once and replay again.

## 5. Report on the issue
- Retitle: `gh issue edit $ARGUMENTS --title "<title>"`: at most 10 words, starting with the item reference and a
  short headline when there is one, e.g. `#3 StateBench: overrated, research not top` or
  `Missed: Mistral Large 4 (never ingested)`.
- One-line outcome: `gh issue comment $ARGUMENTS --body "<what you recorded and where>"`, e.g.
  `Recorded as a too_high example for research items (expires 2027-01-04).`
