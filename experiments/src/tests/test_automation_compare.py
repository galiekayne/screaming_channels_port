from screamingchannels import automation_compare


def test_compare_cra_only_without_template():
    cmds = automation_compare.attack_cmds_for_run("o/", 1000, 0, 0)
    assert len(cmds) == 1
    assert cmds[0][-1] == "cra"


def test_compare_cra_and_tra_with_template():
    cmds = automation_compare.attack_cmds_for_run("o/", 1000, 0, 0, template_dir="t/")
    assert "cra" in [c[-1] for c in cmds]
    assert any("tra_attack" in c for c in cmds)
