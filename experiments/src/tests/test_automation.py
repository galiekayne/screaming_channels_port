import pytest

from screamingchannels import automation


def test_build_collect_cmd_basic():
    cmd = automation.build_collect_cmd("USRP_mini", "/dev/ttyACM0", "c.json", "out/")
    assert "sc-experiment" in cmd
    assert "collect" in cmd
    assert "out/" in cmd


def test_build_collect_cmd_omits_plot_by_default():
    # Unattended sweeps must not pass --plot: it trips the <=200-trace assert
    # and blocks on plt.show() per point.
    cmd = automation.build_collect_cmd("USRP_mini", "/dev/ttyACM0", "c.json", "out/")
    assert "--plot" not in cmd


def test_build_collect_cmd_plot_opt_in():
    cmd = automation.build_collect_cmd("USRP_mini", "/dev/ttyACM0", "c.json", "out/",
                                       plot=True)
    assert "--plot" in cmd


def test_build_collect_cmd_fixed_key():
    cmd = automation.build_collect_cmd("HackRF", "/dev/x", "c.json", "o/",
                                       fixed_key="ab" * 16)
    assert "--fixed-key=%s" % ("ab" * 16) in cmd


def test_build_attack_cmd_cra():
    cmd = automation.build_attack_cmd("out/", 1000, 0, 500, algo="cra")
    assert cmd[-1] == "cra"
    assert "--num-traces=1000" in cmd


def test_build_attack_cmd_tra_requires_template():
    with pytest.raises(ValueError):
        automation.build_attack_cmd("out/", 1000, 0, 0, algo="tra", template_dir=None)


def test_build_attack_cmd_tra_with_template():
    cmd = automation.build_attack_cmd("out/", 0, 0, 0, algo="tra", template_dir="tpl/")
    assert "tra_attack" in cmd
    assert "tpl/" in cmd


def test_get_available_traces(tmp_path):
    for i in range(3):
        (tmp_path / ("avg__%d.npy" % i)).write_bytes(b"x")
    assert automation.get_available_traces(str(tmp_path) + "/") == 3
