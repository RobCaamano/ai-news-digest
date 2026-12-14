import yaml

from digest.config import ROOT

WF = ROOT / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WF / name).read_text())


def test_feedback_workflow_guards_and_sweep():
    wf = load("feedback.yml")
    on = wf[True]  # YAML 1.1 reads the key `on` as boolean True
    assert on["issues"]["types"] == ["opened"] and "schedule" in on and "workflow_dispatch" in on
    find = wf["jobs"]["find"]["steps"][0]
    guard = find["env"]["FROM_READER"]
    assert "contains(github.event.issue.labels.*.name, 'feedback')" in guard
    assert "github.event.issue.user.login == vars.FEEDBACK_AUTHOR" in guard
    assert '.name != "processed"' in find["run"] and '--author "$AUTHOR"' in find["run"]
    proc = wf["jobs"]["process"]
    assert proc["strategy"]["max-parallel"] == 1
    claude = next(s for s in proc["steps"] if s.get("id") == "claude")
    assert claude["uses"].startswith("anthropics/claude-code-action@v1") and claude["continue-on-error"]
    args = claude["with"]["claude_args"]
    assert "--max-turns 30" in args and "WebFetch,WebSearch,Bash(git *)" in args
    assert "digest.tune.publish" in proc["steps"][-1]["run"]
    # The Claude action revokes the token it put on origin; the gate must push with GITHUB_TOKEN.
    assert 'git remote set-url origin "https://x-access-token:${GH_TOKEN}@' in proc["steps"][-1]["run"]


def test_no_shared_concurrency_and_tunables_out_of_env():
    digest, feedback = load("digest.yml"), load("feedback.yml")
    # Deliberately no shared group (GitHub would cancel pending runs); the gate merges data writes instead.
    assert "concurrency" not in feedback
    assert digest.get("concurrency", {}).get("group") != "repo-writes"
    env = digest["jobs"]["digest"]["env"]
    assert not {"CAP_TOP", "CLUSTER_BORDERLINE", "PUBLISH_THRESHOLD"} & set(env)
    assert "git pull --rebase" in digest["jobs"]["digest"]["steps"][-1]["run"]


def test_phone_trigger_skips_when_digest_exists():
    digest = load("digest.yml")
    assert digest[True]["workflow_dispatch"]["inputs"]["if_missing"]["default"] is False
    check = next(s for s in digest["jobs"]["digest"]["steps"] if s.get("id") == "check")
    assert check["if"] == "github.event_name == 'schedule' || inputs.if_missing"
