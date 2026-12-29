import json
import sys

import numpy as np
import pytest
from click.testing import CliRunner

from screamingchannels import automation, automation_compare, reproduce
from screamingchannels.attack import cli as attack_cli
from screamingchannels.automation import Settings


@pytest.fixture
def config(tmp_path):
    f = tmp_path / "config.json"
    f.write_text(json.dumps({"collection": {"num_points": 5000}}))
    return str(f)


def parse(cli, args):
    """Parse the options of a subcommand, without running it."""
    ctx = cli.make_context("tool", list(args), resilient_parsing=True)
    i = next(i for i, arg in enumerate(args) if arg in cli.commands)
    return args[i], cli.commands[args[i]].make_parser(ctx).parse_args(args[i + 1:])[0]


def test_collect_command(config):
    settings = Settings(config, radio="USRP_mini", device="/dev/ttyACM1",
                        fixed_key="ab" * 16, plaintext_file="pts.txt")
    cmd = automation.build_collect_cmd(settings, "out")
    assert "--radio=USRP_mini" in cmd and "--device=/dev/ttyACM1" in cmd
    assert cmd[:3] == [sys.executable, "-m", "screamingchannels.reproduce"]
    name, options = parse(reproduce.cli, cmd[3:])
    assert name == "collect"
    assert options["fixed_key"] == "ab" * 16
    assert options["plaintext_file"] == "pts.txt"
    assert options["target_path"] == "out"
    # it would wait for somebody to close each plot
    assert "--plot" not in cmd
    assert "--plot" in automation.build_collect_cmd(Settings(config, plot=True), "out")


@pytest.mark.parametrize("algo", ["pcc", "pdf"])
def test_attack_command(config, algo):
    settings = Settings(config, profile_dir="profile/x")
    cmd = automation.build_attack_cmd(settings, algo, 1000, "traces")
    assert cmd[3:] == [
        "--norm", "--data-path=traces", "--start-point", "0", "--end-point", "500",
        "--num-traces=1000", "--bruteforce", "attack", "profile/x",
        "--attack-algo", algo, "--variable", "p_xor_k"]
    assert automation.build_attack_cmd(settings, "cra", 10, "t")[-1] == "cra"
    assert "attack" in attack_cli.commands and "cra" in attack_cli.commands


def test_sudo(config):
    cmd = automation.build_attack_cmd(Settings(config, sudo=True), "cra", 1, "t")
    assert cmd[:2] == ["sudo", sys.executable]


@pytest.mark.parametrize("output,summary", [
    ("NUMBER OF CORRECT BYTES: 7\n", "NUMBER OF CORRECT BYTES: 7"),
    ("NUMBER OF CORRECT BYTES: 15\nKEY FOUND!!!", "*** KEY FOUND ***"),
    ("NUMBER OF CORRECT BYTES: 16\n", "*** KEY FOUND *** (all the bytes are correct)"),
    ("Traceback", "no result, check the log"),
])
def test_summary(output, summary):
    assert automation.summarize_attack(output) == summary


class Runs:
    """Record the commands instead of running them."""
    def __init__(self, monkeypatch, collect_codes=()):
        self.commands = []
        self.powers = []
        self.resets = 0
        self.collect_codes = list(collect_codes)
        monkeypatch.setattr(automation, "run_logged", self.run_logged)
        monkeypatch.setattr(automation, "set_power",
                            lambda _dev, power: self.powers.append(power) or True)
        monkeypatch.setattr(automation, "usb_reset_dut", self.reset)
        monkeypatch.setattr(automation.time, "sleep", lambda _s: None)

    def reset(self, _device):
        self.resets += 1

    def run_logged(self, cmd, log_file, _timeout):
        if "collect" in cmd:
            code = self.collect_codes.pop(0) if self.collect_codes else 0
            self.commands.append("collect")
            if code == 0:
                for i in range(20):
                    np.save("%s/avg__%d.npy" % (cmd[-1], i), [1])
            return code
        count = [c for c in cmd if c.startswith("--num-traces")][0].split("=")[1]
        self.commands.append("%s %s" % (cmd[cmd.index("--attack-algo") + 1], count))
        with open(log_file, "w") as f:
            f.write("NUMBER OF CORRECT BYTES: 3")
        return 0


def invoke(main, tmp_path, config, *args):
    result = CliRunner().invoke(main, [
        "--config-file", config, "--profile-dir", str(tmp_path),
        "--base-trace-dir", str(tmp_path / "traces"), "--results-dir", str(tmp_path / "results"),
        "--label", "T", "--trace-counts", "10,20,30", *args])
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return result


def test_automation_attacks_after_each_collection(tmp_path, config, monkeypatch):
    runs = Runs(monkeypatch)
    result = invoke(automation.main, tmp_path, config, "--num-runs", "2",
                    "--power-levels", "3,0")
    assert result.exit_code == 0, result.output
    assert runs.commands == ["collect", "pcc 10", "pcc 20"] * 4
    assert runs.powers == ["3", "0", "3", "0"]
    assert "Skipping 30 - only 20 traces available" in result.output
    assert (tmp_path / "traces" / "T_run02_TX_0_5000Traces").is_dir()
    assert (tmp_path / "results" / "T_attack_results" / "run01_3"
            / "attack_pcc_3_10traces.txt").exists()


def test_compare_collects_everything_first(tmp_path, config, monkeypatch):
    runs = Runs(monkeypatch)
    result = invoke(automation_compare.main, tmp_path, config, "--num-runs", "2")
    assert result.exit_code == 0, result.output
    assert runs.commands == ["collect"] * 2 + ["pcc 10", "pcc 20", "pdf 10", "pdf 20"] * 2
    assert (tmp_path / "results" / "T_attack_results" / "pdf" / "run02_3").is_dir()


def test_collection_is_retried_after_a_reset(tmp_path, config, monkeypatch):
    runs = Runs(monkeypatch, collect_codes=[None, 0])
    invoke(automation.main, tmp_path, config, "--num-runs", "1")
    assert runs.commands[:2] == ["collect", "collect"] and runs.resets == 1


def test_reuse_traces(tmp_path, monkeypatch):
    runs = Runs(monkeypatch)
    folder = tmp_path / "old"
    folder.mkdir()
    for i in range(12):
        np.save(folder / ("avg__%d.npy" % i), [1])
    result = CliRunner().invoke(automation_compare.main, [
        "--reuse-trace-dir", str(folder), "--profile-dir", str(tmp_path),
        "--results-dir", str(tmp_path / "results"), "--trace-counts", "10"])
    assert result.exit_code == 0, result.output
    assert runs.commands == ["pcc 10", "pdf 10"] and runs.powers == []


@pytest.mark.parametrize("args,message", [
    ([], "--profile-dir is needed"),
    (["--power-levels", "9"], "9 is not one of"),
    (["--trace-counts", "many"], "list of numbers"),
    (["--config-file", "missing.json"], "does not exist"),
])
def test_mistakes_are_found_before_starting(config, args, message):
    result = CliRunner().invoke(automation.main, ["--config-file", config, *args])
    assert result.exit_code == 2
    assert message in result.output


def test_config_file_is_needed(tmp_path):
    result = CliRunner().invoke(automation.main, ["--profile-dir", str(tmp_path)])
    assert result.exit_code == 2 and "--config-file is needed" in result.output


def test_existing_traces_are_not_overwritten(tmp_path, config, monkeypatch):
    runs = Runs(monkeypatch)
    old = tmp_path / "traces" / "T_run01_TX_3_5000Traces"
    old.mkdir(parents=True)
    np.save(old / "avg__0.npy", [7])
    result = invoke(automation.main, tmp_path, config, "--num-runs", "1")
    assert result.exit_code == 2 and "already has traces" in result.output
    assert runs.commands == [] and np.load(old / "avg__0.npy") == [7]


def test_retry_does_not_keep_traces_of_the_failed_attempt(tmp_path, config, monkeypatch):
    # The key changes at each attempt, so the traces cannot be mixed.
    Runs(monkeypatch)
    saved = [15, 5]

    def fail(cmd, _log_file, _timeout):
        for i in range(saved.pop(0)):
            np.save("%s/avg__%d.npy" % (cmd[-1], i), [1])
        return 1
    monkeypatch.setattr(automation, "run_logged", fail)
    folder = tmp_path / "c"
    assert not automation.collect_traces(Settings(config), "3", str(folder))
    assert automation.count_traces(str(folder)) == 5


def test_timeout(tmp_path):
    sleep = [sys.executable, "-c", "import time; time.sleep(30)"]
    assert automation.run_logged(sleep, str(tmp_path / "log"), 0.2) is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="uses sudo")
def test_timeout_with_sudo(tmp_path, monkeypatch):
    # We may not kill a process of root: timeout(1) has to do it, inside sudo.
    fake = tmp_path / "sudo"
    fake.write_text('#!/bin/sh\necho "$@" > %s\nexec "$@"\n' % (tmp_path / "args"))
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    cmd = ["sudo", sys.executable, "-c", "import time; time.sleep(30)"]
    assert automation.run_logged(cmd, str(tmp_path / "log"), 1) is None
    assert (tmp_path / "args").read_text().startswith("timeout ")
    ok = ["sudo", sys.executable, "-c", "raise SystemExit(3)"]
    assert automation.run_logged(ok, str(tmp_path / "log"), 10) == 3
