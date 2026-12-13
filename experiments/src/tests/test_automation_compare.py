from screamingchannels import automation, automation_compare


def test_apply_settings_updates_automation_globals():
    saved = (automation.DEVICE, automation.RADIO, automation.CONFIG_FILE)
    try:
        automation_compare.apply_settings("/dev/foo", "HackRF", "my.json")
        assert automation.DEVICE == "/dev/foo"
        assert automation.RADIO == "HackRF"
        assert automation.CONFIG_FILE == "my.json"
    finally:
        automation.DEVICE, automation.RADIO, automation.CONFIG_FILE = saved


def test_compare_folders_use_compare_results_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(automation_compare, "RESULTS_DIR", str(tmp_path / "cmp") + "/")
    monkeypatch.setattr(automation_compare, "BASE_TRACE_DIR", str(tmp_path / "tr") + "/")
    collection_dir, results_subdir = automation_compare.compare_folders("3")
    assert results_subdir.startswith(str(tmp_path / "cmp"))
    assert "compare" in collection_dir
    import os
    assert os.path.isdir(results_subdir)
    assert os.path.isdir(collection_dir)


def test_compare_cra_only_without_template():
    cmds = automation_compare.attack_cmds_for_run("o/", 1000, 0, 0)
    assert len(cmds) == 1
    assert cmds[0][-1] == "cra"


def test_compare_cra_and_tra_with_template():
    cmds = automation_compare.attack_cmds_for_run("o/", 1000, 0, 0, template_dir="t/")
    assert "cra" in [c[-1] for c in cmds]
    assert any("tra_attack" in c for c in cmds)
