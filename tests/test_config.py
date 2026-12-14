from digest.config import ROOT, load_settings


def test_settings_yaml_and_env_override(tmp_path, monkeypatch):
    import shutil
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "config" / "settings.yaml").write_text("cap_top: 2\npublish_threshold: 6.5\n")
    monkeypatch.delenv("CAP_TOP", raising=False)
    s = load_settings(tmp_path)
    assert s.cap_top == 2 and s.publish_threshold == 6.5 and s.cap_quick == 8   # unset key -> code default
    monkeypatch.setenv("CAP_TOP", "4")
    assert load_settings(tmp_path).cap_top == 4


def test_repo_settings_yaml_matches_defaults():
    s = load_settings(ROOT)
    assert (s.cluster_same_story, s.cluster_borderline, s.cap_top) == (0.86, 0.84, 5)
