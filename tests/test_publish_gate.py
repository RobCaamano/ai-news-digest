"""The feedback gate on a real temporary git repo with a bare 'origin'; gh and pytest are faked."""
import subprocess

import pytest

from digest import feedback as fb
from digest.tune import publish

EX = """examples:
  - {issue: %d, digest_date: 2026-11-04, cluster_id: c%d, headline: "H%d", verdict: too_high, expires: 2027-01-01}
"""


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    sh(tmp_path, "git", "init", "-q", "--bare", "-b", "main", str(origin))
    sh(tmp_path, "git", "clone", "-q", str(origin), str(work))
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        sh(work, "git", "config", k, v)
    (work / "prompts").mkdir()
    (work / "prompts" / "triage.md").write_text("rubric\n")
    (work / "config").mkdir()
    (work / "config" / "feedback.yaml").write_text(fb.dump(fb.parse(EX % (1, 1, 1))))
    (work / "digest").mkdir()
    (work / "digest" / "code.py").write_text("x = 1\n")
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-qm", "init")
    sh(work, "git", "push", "-q", "origin", "main")
    calls = []

    def fake_gh(*args):
        calls.append(args)
        if args[:2] == ("pr", "view"):
            if not any(c[:2] == ("pr", "create") for c in calls):
                raise publish.GateError("no pull requests found")
            return "42\n"
        return ""

    monkeypatch.setattr(publish, "gh", fake_gh)
    monkeypatch.setattr(publish, "run_tests", lambda root: (True, ""))
    return work, origin, calls


def remote_file(origin, ref, path):
    return subprocess.run(["git", "--git-dir", str(origin), "show", f"{ref}:{path}"],
                          capture_output=True, text=True).stdout


def add_example(work, n):
    f = fb.read(work / "config" / "feedback.yaml")
    f.examples += fb.parse(EX % (n, n, n)).examples
    (work / "config" / "feedback.yaml").write_text(fb.dump(f))


def labelled(calls):
    return any(c[:2] == ("issue", "edit") and "processed" in c for c in calls)


def test_data_only_goes_to_main(repo):
    work, origin, calls = repo
    add_example(work, 2)
    assert publish.publish(work, 2) == 0
    assert {e.issue for e in fb.parse(remote_file(origin, "main", "config/feedback.yaml")).examples} == {1, 2}
    assert labelled(calls) and not any(c[:2] == ("pr", "create") for c in calls)


def test_rules_go_to_pr_and_pending_resolved(repo):
    work, origin, calls = repo
    (work / "prompts" / "triage.md").write_text("rubric\nnew rule\n")
    f = fb.read(work / "config" / "feedback.yaml")
    f.examples[0].absorbed_by_pr = "pending"
    f.preferences.append(fb.Preference(issue=5, text="fewer listicles", pr="pending"))
    (work / "config" / "feedback.yaml").write_text(fb.dump(f))
    assert publish.publish(work, 5) == 0
    assert remote_file(origin, "tune/issue-5", "prompts/triage.md") == "rubric\nnew rule\n"
    assert remote_file(origin, "main", "prompts/triage.md") == "rubric\n"           # rules never land on main
    data = fb.parse(remote_file(origin, "main", "config/feedback.yaml"))
    assert data.examples[0].absorbed_by_pr == 42 and data.preferences[0].pr == 42
    create = next(c for c in calls if c[:2] == ("pr", "create"))
    assert "--body-file" in create and labelled(calls)


def test_out_of_scope_reverted_and_invalid_yaml_rejected(repo):
    work, origin, calls = repo
    (work / "digest" / "code.py").write_text("x = 2\n")
    (work / "new_script.sh").write_text("echo hi\n")
    (work / "config" / "feedback.yaml").write_text("examples: [{issue: oops}]\n")
    assert publish.publish(work, 3) == 1                              # nothing allowed left -> retry later
    assert (work / "digest" / "code.py").read_text() == "x = 1\n" and not (work / "new_script.sh").exists()
    gate_note = next(c for c in calls if c[:2] == ("issue", "comment") and "Feedback gate" in c[-1])[-1]
    assert "digest/code.py" in gate_note and "new_script.sh" in gate_note and "invalid" in gate_note
    assert "next daily sweep" in calls[-1][-1] and not labelled(calls)


def test_concurrent_run_is_merged_not_clobbered(repo, tmp_path):
    work, origin, calls = repo
    other = tmp_path / "other"                                       # a second runner, same starting commit
    sh(tmp_path, "git", "clone", "-q", str(origin), str(other))
    for k, v in (("user.name", "t"), ("user.email", "t@t")):
        sh(other, "git", "config", k, v)
    add_example(work, 2)
    add_example(other, 3)
    assert publish.publish(work, 2) == 0
    assert publish.publish(other, 3) == 0                            # starts from the old commit; merged onto the newer main
    issues = {e.issue for e in fb.parse(remote_file(origin, "main", "config/feedback.yaml")).examples}
    assert issues == {1, 2, 3}


def test_test_failure_and_no_change_leave_issue_unprocessed(repo, monkeypatch):
    work, origin, calls = repo
    assert publish.publish(work, 4) == 1 and "no allowed file" in calls[-1][-1]
    add_example(work, 4)
    monkeypatch.setattr(publish, "run_tests", lambda root: (False, "1 failed"))
    assert publish.publish(work, 4) == 1 and "tests failed" in calls[-1][-1]
    assert not labelled(calls)
    assert publish.fail(4, "action errored") == 1 and "action errored" in calls[-1][-1]


def test_gh_failure_becomes_gate_error(monkeypatch):
    monkeypatch.setattr(publish.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 1, "", "pull request create failed: GraphQL: not permitted"))
    with pytest.raises(publish.GateError, match="gh pr create: pull request create failed"):
        publish.gh("pr", "create", "--title", "x")
