# AI News Digest

A free, scheduled pipeline that collects AI/tech news, clusters duplicate coverage, ranks stories by importance with Gemini (free tier), and writes a short plain-text morning digest to `out/latest.txt`. An iPhone Shortcut fetches that file at 8:00 AM ET and sends it to you by iMessage. The pipeline itself never sends anything.

```
ingest → normalize/dedupe (seen.json) → embed + cluster → triage (LLM) → publish / hold / drop
       → enrich (article text) → model registry + leaderboard events → synthesize (LLM)
       → validate + attach links (code) → render → out/latest.txt + state/
```

Cost: $0. It uses only the Gemini API free tier and GitHub Actions minutes, at about 10–15 Gemini requests per run.

**To use it, fork this repo** (see [Setup](#1-repository)). Each copy commits its own digests and state back to itself every day, and your feedback tunes your copy's config, so everyone runs their own fork.

---

## Setup

### 1. Repository
1. **Fork this repo** to your account. A fork of a public repo is public, so your digests, state, and feedback issues will be visible to anyone. If you want them private, create an empty private repository instead and push a clone of this repo to it.
2. In your fork, open the **Actions** tab and enable workflows. GitHub keeps workflows in a fork, including the schedules, turned off until you do.
3. Go to **Settings → Actions → General → Workflow permissions**, select **Read and write permissions**, and save. The workflow commits `out/` and `state/` back to the repo.

### 2. Gemini API key (use a dedicated Google Cloud project)
Free-tier rate limits apply **per Google Cloud project**, not per key. Create a new project just for this digest so other experiments can't use up its daily quota.

1. Go to https://aistudio.google.com/apikey → **Create API key** → **Create API key in new project** (or choose a new, empty project).
2. Leave billing **off** on that project. On the free tier, a quota overrun returns an error instead of a bill.
3. In GitHub: **Settings → Secrets and variables → Actions → New repository secret**
   - `GEMINI_API_KEY`: the key from step 1.
   - `ARTIFICIAL_ANALYSIS_API_KEY` (optional): a free key from https://artificialanalysis.ai (create an account, then generate a key on the Insights Platform). Without it, only LMArena leaderboards are tracked.

### 3. First run
1. Go to **Actions → AI Digest → Run workflow**.
2. The first run looks back 36 hours. It **records baselines** for the GitHub watchlist and leaderboards without reporting them, so you won't get a flood of "new releases".
3. Check that a commit "digest: YYYY-MM-DD" appeared and that `out/latest.txt` starts with `AI Digest — <today>`.

After that, it runs on a schedule at 3:07 EST / 4:07 EDT, with a backup slot at 6:07 EST / 7:07 EDT. GitHub's scheduled runs are best-effort and can be delayed or skipped outright. The backup slot exits right away if today's digest already exists; manual runs always regenerate it. Because both slots can be skipped, the phone also starts the workflow at 6:00 AM (see [Morning trigger](#6-morning-trigger-600-am)).

### Running locally
```bash
uv venv -p 3.14 .venv && uv pip install -p .venv -r requirements.txt
export GEMINI_API_KEY=...
.venv/bin/python -m digest.main --mode daily --dry-run      # prints digest, writes only out/dry/, no state changes
.venv/bin/python -m digest.main --mode daily --since 2026-12-13T00:00:00Z
.venv/bin/python -m pytest -q                               # offline tests (Gemini + HTTP mocked)
```
Dry runs still use real Gemini requests (about the same number as a real run). Real `state/` is never touched. Instead, everything a real run *would* store goes to `out/dry/state/`, including the model registry, leaderboard snapshots and triage log, so you can inspect it.

---

## iPhone Shortcut (8:00 AM iMessage)

### 1. GitHub token (this repo only)
1. GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. **Repository access:** *Only select repositories* → this repo.
3. **Permissions → Repository permissions:** **Contents: Read-only** (to fetch the digest) and **Actions: Read and write** (for the [morning trigger](#6-morning-trigger-600-am)). Leave everything else at *No access*. Actions write can start, cancel or re-run workflows; it can't change code or workflow files. To add it to an existing token, open the token and click **Edit**; the token value doesn't change.
4. Set an expiry (e.g. 1 year), **write the expiry date down**, and copy the token. When it expires, the Shortcut's fetch fails and you get the "missing" message instead of the digest.

### 2. Create the automation
In the **Shortcuts** app: **Automation** tab → **+** → **Time of Day** → **8:00 AM**, **Daily** → select **Run Immediately** (not "Run After Confirmation") and turn off **Notify When Run** if you like → **Next** → **New Blank Automation**.

### 3. Add these actions, in order
1. **Get Contents of URL**
   - URL: `https://api.github.com/repos/<owner>/<repo>/contents/out/latest.txt`
   - Tap **Show More**. Method: **GET**.
   - Headers: add two:
     - `Authorization` → `Bearer <your token>`
     - `Accept` → `application/vnd.github.raw+json`
2. **Format Date**: Date: **Current Date**; Date Format: **Custom**, `yyyy-MM-dd`.
3. **If**: Input: **Contents of URL**; Condition: **contains**; Text: **Formatted Date** (select the variable).
   - Inside **If**: **Send Message**. Message: **Contents of URL**; Recipients: your own phone number / Apple ID.
   - **Otherwise**: **Send Message**. Message: `⚠️ AI digest missing for ` + **Formatted Date** + `. Check Actions.`; Recipients: yourself.
   - **End If**
4. **Show Notification**: `AI digest ready` (a backup ping).

This date check works because the first line of every digest starts with `AI Digest — YYYY-MM-DD` (America/New_York date), followed by the day rating. A stale file from yesterday therefore triggers the warning.

### 4. Test it
Temporarily set the automation time a couple of minutes ahead, **lock the phone**, and confirm the message arrives without any confirmation prompt. Then set it back to 8:00 AM.

### 5. Security
**Never share this Shortcut.** It contains your GitHub token. If you think the token leaked, revoke it in GitHub and create a new one.

### 6. Morning trigger (6:00 AM)
GitHub's scheduler sometimes skips runs entirely, so a second automation starts the workflow itself at 6:00 AM. The run sends `if_missing`, so if a cron slot already produced today's digest, the run still appears in Actions but skips every step after checkout (about 15 seconds, no Gemini calls, no commit). Running the workflow by hand from the Actions tab still always regenerates.

1. **Token:** use the same token as the 8:00 Shortcut. It needs **Actions: Read and write** (see step 1).
2. **Automation:** **Automation** tab → **+** → **Time of Day** → **6:00 AM**, **Daily** → **Run Immediately** → **New Blank Automation**.
3. **Get Contents of URL**
   - URL: `https://api.github.com/repos/<owner>/<repo>/actions/workflows/digest.yml/dispatches`
   - Tap **Show More**. Method: **POST**.
   - Headers: add three:
     - `Authorization` → `Bearer <your token>`
     - `Accept` → `application/vnd.github+json`
     - `X-GitHub-Api-Version` → `2022-11-28`
   - Request Body: **JSON**, with two fields:
     - `ref` (Text) → `main`
     - `inputs` (Dictionary) → add `if_missing` (Boolean) → **True**
4. **Test it:** tap the automation's play button. Within a minute, **Actions → AI Digest** shows a new *workflow_dispatch* run. If today's digest already exists, it finishes in seconds and its later steps are marked skipped; otherwise it builds the digest. A wrong token or URL fails silently on the phone, so check that the run appears. If it doesn't, the 8:00 Shortcut still sends the "missing" warning.

A run takes well under 20 minutes, so the digest is ready long before 8:00. The same security rule applies: never share this automation.

---

## Feedback

Every item in the digest is numbered (1, 2, 3, … across all sections), so you can text yourself feedback about it. Your phone automation turns any message to yourself containing `feedback:` into a GitHub issue labelled `feedback`. The digest never contains that string, so it can't trigger itself.

Examples: `feedback: #3 was overrated, incremental paper`, `feedback: #1 should have been top`, `feedback: more eval methodology, less funding news`, `feedback: you missed the Mistral Large 4 release`.

**What happens** (`.github/workflows/feedback.yml`):
1. On a new issue with the `feedback` label from `FEEDBACK_AUTHOR`, Claude Code (in Actions, on your Claude subscription) follows `.claude/commands/process-feedback.md`:
   - It resolves `#N` against the digest you had at the time. That's the last one delivered at 08:00 ET before the issue was created (`python -m digest.feedback_resolve`).
   - For "missed" feedback it searches two days of triage and ingest logs, and tells you whether the story was never ingested, scored too low, held and lost, or cut by caps.
   - It records the feedback with minimal edits:
     - **Example** (`config/feedback.yaml`): a story plus your verdict (`too_high`, `too_low`, `wrong_section`, `good`, `bad`).
     - **Preference** (`config/feedback.yaml`): a one-sentence rule of thumb.
     - **Rule or config edit**: `prompts/*.md`, `config/{sources,watchlist,keywords,settings}.yaml`.
   - When three or more examples point the same way, it proposes a rule.
   - It retitles the issue and comments the outcome.
   - Claude can't push, browse the web, or run anything but the digest's own tools.
2. A deterministic gate (`python -m digest.tune.publish`) then:
   - reverts any edit outside those files and validates `feedback.yaml`;
   - runs the tests;
   - commits `feedback.yaml` to main, merged entry by entry so concurrent runs never overwrite each other;
   - puts rule edits on branch `tune/issue-N` with a PR. The PR body includes a 7-day replay: logged stories re-triaged under the new rules, showing what would enter or leave the digest. **PRs are never merged automatically.**
   - labels the issue `processed`.
3. **How the next digest uses it:**
   - Each triage batch sees the 6 most similar examples and all active preferences (up to 15, newest wins on conflict).
   - Synthesis sees the preferences.
   - Feedback can shift emphasis and calibration, never the hard rules, caps, or code-computed scores.
   - Entries expire after 60 days.
4. **When a tune PR closes:**
   - Merged: its preferences are deleted (they're rules now).
   - Closed without merging: they go back to being soft preferences.
5. If the Claude step fails (or changes nothing), the issue gets a comment and stays unlabelled. A daily sweep (14:37 UTC, or *Run workflow* manually) retries every open `feedback` issue without `processed`.

**One-time setup:**
- Install the Claude GitHub App on this repo: https://github.com/apps/claude
- Run `claude setup-token` locally (needs a Pro/Max plan), then add the token as repository secret `CLAUDE_CODE_OAUTH_TOKEN`.
- If you forked: Settings → General → Features → enable **Issues** (forks start with them off).
- Add repository **variable** `FEEDBACK_AUTHOR` with your GitHub login. Issues from anyone else are ignored.
- Create the labels `feedback` and `processed`. Your automation must set `feedback` **when it creates** the issue; if it's added later, the daily sweep picks the issue up instead.
- Settings → Actions → General → Workflow permissions: enable **Allow GitHub Actions to create and approve pull requests**. The setting also needs read and write permissions.

---

## Sources

Configured in `config/sources.yaml` (name, kind, url, enabled, max_items). Every source here was checked on 2026-12-14.

| Kind | Sources |
|---|---|
| lab_blog | OpenAI, Google AI blog, Gemini blog, Google DeepMind; **Anthropic and Mistral news via their sitemaps** (`handler: sitemap`): no feed exists, so any `/news/` URL not in the sitemap on the previous run counts as a new post, titled from the page's metadata. The first run only records a baseline (`state/sitemaps.json`); more than 10 new URLs at once is treated as a site restructure and re-baselined silently. |
| research_blog | Google Research, Microsoft Research, Ai2, Apple ML Research, NVIDIA Developer blog |
| newsletter | Simon Willison (Atom), Import AI (the author's `jack-clark.net` mirror: Substack returns 403 to GitHub Actions), Hugging Face blog |
| paper | Hugging Face Daily Papers API (upvotes = engagement) |
| models_hub | HF trending models (likes; ≤14 days old); **new models from watched HF orgs** (deepseek-ai, mistralai, Qwen, meta-llama, moonshotai, google, nvidia, …) covering labs without a news feed |
| community | Hacker News (Algolia API, ≥80 points, AI-keyword title filter), r/LocalLLaMA top-of-day RSS (returns 404 since mid-November 2026; r/MachineLearning is configured but disabled: Reddit answers 429 to a second request from Actions) |
| cloud | AWS What's New, Google Cloud AI/ML blog, Azure updates. These are **keyword-prefiltered in code** (`config/keywords.yaml → cloud`) before any LLM call. |
| github | Releases of `config/watchlist.yaml` repos. **Major versions only** (see below). |
| leaderboards | LMArena Text, Text (Coding category) and Agent (HF dataset `lmarena-ai/leaderboard-dataset`, CC-BY-4.0, via the datasets-server `/filter` API, retried once because it fails while warming up); Artificial Analysis Intelligence Index (free `/api/v2/language/models/free`, optional key; the free tier has no coding index) |

**GitHub "major" rule:** a release counts only if the major version increments (2.x → 3.0). For 0.x projects, a minor bump counts (0.3 → 0.4), as does 0.x → 1.0. Patches, pre-releases, and minor releases on ≥1.x lines are ignored. Monorepo tags such as `langchain-core==1.0.0` are tracked per package; use `packages:` in the watchlist to choose which ones.

### Known gaps
- **No grounded web search sweep.** Google has closed `gemini-2.5-flash`, `2.5-flash-lite`, and `2.5-pro` to new API users. Those were the only models with free Google Search grounding, and Gemini 3.x has no free-tier grounding. The code is kept (`digest/sources/search.py`) behind `SEARCH_ENABLED=false`. If your key can still use `gemini-2.5-flash`, set `SEARCH_ENABLED=true`.
- **No X/Twitter** (no free API).
- **Labs without a news feed or usable sitemap:** Meta AI (no sitemap), xAI (403), DeepSeek, and Qwen. The Qwen blog feed (qwenlm.github.io) has been stale since Sep 2025. Open-weight releases from these labs are covered through the HF org listings. Closed-model news from xAI arrives through Hacker News, Reddit, Simon Willison, and newsletters, so it is typically corroborated a few hours later.
- **NVIDIA Research** has no working research-only feed. The NVIDIA Developer blog is used instead.
- **Reddit** rate-limits and often blocks datacenter IPs (GitHub Actions). If it shows up in the "Silent sources" footer, disable it in `sources.yaml`.
- **Reddit RSS has no scores**, so Reddit items carry no engagement signal. They still count toward corroboration.

---

## How ranking works

1. **Clustering** (`gemini-embedding-2`, 768-d, text prefix `task: sentence similarity | query: …`, because this model has no `task_type` parameter). Pairs with cosine ≥ `CLUSTER_SAME_STORY` (0.86) are merged, but only if the two groups' *average* similarity also clears 0.86, which stops a single pair from chaining unrelated groups. Two items from the same source are never merged by embedding. Pairs in [`CLUSTER_BORDERLINE` 0.84, 0.86) are sent to triage as "possibly same story", and they merge only if triage confirms. The default is 0.84 rather than 0.80: on live data, unrelated short headlines routinely score 0.80–0.85 with this model, and flash-lite triage wrongly confirmed several of them. Items with the same canonical URL always merge. Code-generated text, such as HN points or HF likes, is never embedded. Each cluster's **primary** link is the most authoritative source (paper/leaderboard < lab/research blog < cloud/github < newsletter < models_hub < community < search). **Corroboration** is the number of distinct sources.
2. **Cross-day:** clusters with cosine ≥ 0.86 to a story published in the last 7 days are tagged as follow-ups. They appear only if triage says they're materially new.
3. **Triage** (`prompts/triage.md`) scores impact, novelty, category, and evidence for ~25 clusters per call.
4. **Final score (code):** `0.6·impact + 0.2·novelty + log1p(normalized_signal)/3 + 1.5·(min(corroboration,3) − 1)`
   - `normalized_signal` = raw engagement ÷ per-source reference (`signal_ref` in `sources.yaml`: HN points/100, paper upvotes/20, HF likes/100).
   - A single-source story whose primary isn't a paper/lab/research/leaderboard source **can't take a top-3 slot** unless impact ≥ 9.
5. **Buckets:**
   - impact ≥ 9 → publish.
   - Age < 8h, impact ≥ 6, low engagement (< 0.5 normalized), and the source *has* an engagement metric → **hold** once in `state/developing.json` and re-triage next run with fresh engagement. Lab blogs are never held because their engagement never changes.
   - Otherwise publish if the final score ≥ 5.
6. **Leaderboard events** (new #1, new top-15 entry, ±3 moves or any top-3 change, "now independently confirmed") are computed in code by diffing daily snapshots, and are scored in code without an LLM.
7. **Enrichment** gives the writer real material. For articles it extracts the page text. For papers it takes the abstract, results, conclusion/limitations and intro sections of the arXiv full text (HTML version), falling back to the abstract. It also adds one corroborating report from a different site when the cluster has one. The top 8 stories get up to ~2,000 words of source text each, the rest ~700.
8. **Synthesis** (`prompts/synth.md`) writes each story as a self-contained read: Top stories get 3–4 paragraphs (what happened, how it works, the numbers, caveats, what it means for you), and other sections one substantial paragraph each. Links are supporting evidence, not required reading. Output is structured and cites story IDs only. Code then drops stories with unknown IDs, scrubs any URLs from prose, keeps Research/Platform to stories triage categorized as `research`/`platform`, enforces caps and the top-3 rule, and attaches up to 3 cleaned evidence links on different sites (primary first), plus "(+N more sources)".
9. **📊 Models & Leaderboards** is the last section (before the footer), built entirely in code. For each leaderboard it shows the top 10 with one row per model (its best effort variant), then the raw top 10 (all variants) when that differs. It also lists changes since the last snapshot, and models newly added to the registry with their stated specs, self-reported claims, and any independent leaderboard rank.
10. **The glance** opens the message, so it fits the lines a phone shows before you expand it: line 1 is `AI Digest — <date> · <day rating>`, then each Top story as a short headline (≤ ~6 words, written by synthesis) with its number.
    - **Breaking** (🚨) = triage impact ≥ 9 (the rubric reserves it for frontier launches, a new #1, and industry-wide deals) **and** an authoritative primary source (lab/research blog, paper, leaderboard) or ≥ 2 independent sources. Triage alone isn't trusted: it once rated a single Reddit post about a mid-tier open model 9. Breaking stories lead the Top section.
    - **Day rating:** 📈 Big news day if anything is breaking; 📰 Normal news day if at least 2 stories have impact ≥ 8; otherwise 😴 Slow news day.
11. If synthesis fails on every model, a **headlines-only** digest is sent with `⚠️ Synthesis unavailable today: headlines only`.

### Models (env-configurable)
| Env | Default | Notes |
|---|---|---|
| `TRIAGE_MODELS` | `gemini-3.5-flash-lite,gemini-3.1-flash-lite` | low thinking, temp 0.1 |
| `SYNTH_MODELS` | `gemini-3.8-flash,gemini-3.6-flash,gemini-3-flash-preview,gemini-3.5-flash-lite` | temp 0.3. `gemini-2.5-pro` is closed to new users. |
| `EMBED_MODEL` | `gemini-embedding-2` | |
| `SEARCH_MODEL` | `gemini-2.5-flash` | only used if `SEARCH_ENABLED=true` |

On 429/500/503, a call is retried up to 4 times. The wait honors the server's `RetryInfo` when present and otherwise backs off exponentially from 8s. If a 429 asks for a wait over 60s (daily quota exhausted), or retries run out, the next model in the chain is tried. Per-run usage is logged to `state/usage/YYYY-MM-DD.json`.

---

## Tuning guide

Tunables (caps, thresholds, clustering) live in `config/settings.yaml`. An environment variable with the same name in upper case (e.g. `PUBLISH_THRESHOLD=5.5`) overrides the file for one run.

- **`state/triage_log/YYYY-MM-DD.jsonl`** has one row per cluster: title, sources, corroboration, signal, LLM scores, final score, and bucket. Use it to:
  - Find good stories that were dropped (`bucket: drop` with high impact) and lower `PUBLISH_THRESHOLD`, or adjust the rubric in `prompts/triage.md`.
  - Find noise that got published, then tighten the rubric (e.g. add a "score ≤3" line for that pattern).
  - Check clustering: look for the same story in two rows. If it happens often, lower `CLUSTER_SAME_STORY` (e.g. 0.84). If unrelated stories merge (`also reported as:` lines in the prompt, or odd corroboration counts), raise it.
- **`out/archive/`** holds every digest that was sent (`.txt`), plus a `.json` that maps each item number to its story, scores and sources, for judging overall quality over a week.
- **Sources:** edit `config/sources.yaml` (set `enabled: false` to pause one). Add RSS/Atom feeds with no code changes. Keep the cloud keyword list in `config/keywords.yaml` tight to save triage tokens.
- **Watchlist:** edit `config/watchlist.yaml`. A new repo is baselined silently on its first run.
- **Silent sources:** the footer lists sources that returned nothing or errored for `SOURCE_SILENT_DAYS` (3) consecutive runs. Feeds that are alive but quiet don't count, because health uses the number of entries fetched, not entries in the time window.

## State files
| Path | Purpose |
|---|---|
| `state/last_run.json` | Window start (= last success − 2h; the first run covers 36h) |
| `state/seen.json` | Canonical-URL hashes already handled (pruned after 30 days) |
| `state/developing.json` | Held stories awaiting re-triage |
| `state/published.json` + `.npz` | Last 7 days of published headlines + embeddings (follow-up detection) |
| `state/releases.json` | Last seen version per watched repo/package |
| `state/sitemaps.json` | Known news URLs per sitemap source (Anthropic, Mistral) |
| `state/models.json` | Model registry (aliases, self-reported claims, leaderboard positions) |
| `state/leaderboards/{board}/{date}.json` | Daily snapshots |
| `state/source_health.json`, `state/usage/`, `state/triage_log/` | Monitoring and tuning. Triage rows include the exact triage input (`brief`), so they can be replayed |
| `state/ingest_log/{date}.jsonl` | Every item fetched (title, URL, source), for diagnosing "you missed X" (pruned after 14 days) |
| `config/feedback.yaml` | Reader feedback: calibration examples and preferences (see Feedback) |

Leaderboard data: [LMArena](https://lmarena.ai) (CC-BY-4.0) and [Artificial Analysis](https://artificialanalysis.ai). Attribution is required, and the digest adds a credit line whenever it uses their data.
