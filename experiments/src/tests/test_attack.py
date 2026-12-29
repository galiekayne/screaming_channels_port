"""
sc-attack must give the same results as the original Python 2 implementation.

data/python2_reference.npz has a small synthetic data set and what the original
code computed from it (with Python 2.7, numpy 1.16, scipy 1.2).
"""
import os
import pickle
import re
import sys
import types

import numpy as np
import pytest
from click.testing import CliRunner

from screamingchannels import attack

REFERENCE = os.path.join(os.path.dirname(__file__), "data", "python2_reference.npz")


@pytest.fixture(scope="module")
def reference():
    return dict(np.load(REFERENCE))


@pytest.fixture(scope="module")
def data(reference, tmp_path_factory):
    base = tmp_path_factory.mktemp("data")
    for which in ("profile", "attack"):
        folder = base / which
        folder.mkdir()
        for i, trace in enumerate(reference[which + "_traces"]):
            np.save(folder / ("avg__%d.npy" % i), trace / 1000)
        (folder / "pt_.txt").write_text(
            "\n".join(bytes(p).hex() for p in reference[which + "_pt"]))
        (folder / "key_.txt").write_text(bytes(reference[which + "_key"]).hex())
    return base


def run(data_path, *args, options=()):
    result = CliRunner().invoke(attack.cli, [
        "--data-path", str(data_path), "--num-key-bytes", "2", *options,
        *map(str, args)])
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return result


@pytest.fixture(scope="module")
def profile_r(data, tmp_path_factory):
    out = tmp_path_factory.mktemp("r")
    result = run(data / "profile", "profile", out, "--pois-algo", "r",
                 "--num-pois", 2, "--poi-spacing", 1, options=["--norm"])
    assert result.exit_code == 0, result.output
    return out


def assert_result(output, reference, algo):
    guess = re.search(r"Best Key Guess:(.*)", output)[1].split()
    pge = re.search(r"PGE: {3,}(.*)", output)[1].split()
    assert [int(g, 16) for g in guess] == list(reference[algo + "_guess"])
    assert [int(p) for p in pge] == list(reference[algo + "_pge"])
    assert "NUMBER OF CORRECT BYTES: 2" in output


def assert_profile(folder, reference, prefix):
    for name in ("POIS", "PROFILE_RS", "PROFILE_RZS", "PROFILE_MEANS",
                 "PROFILE_STDS", "PROFILE_COVS"):
        np.testing.assert_allclose(np.load(folder / (name + ".npy")),
                                   reference["%s_%s" % (prefix, name)],
                                   rtol=1e-6, atol=1e-9, err_msg=name)


def test_profile_r_same_as_python2(profile_r, reference):
    assert_profile(profile_r, reference, "r")


def test_profile_snr_same_as_python2(data, reference, tmp_path):
    result = run(data / "profile", "profile", tmp_path / "new" / "dir",
                 options=["--norm"])
    assert result.exit_code == 0, result.output
    assert_profile(tmp_path / "new" / "dir", reference, "snr")


@pytest.mark.parametrize("algo,extra", [("pcc", []), ("pdf", ["--pooled-cov"])])
def test_profiled_attack_same_as_python2(data, profile_r, reference, algo, extra):
    result = run(data / "attack", "attack", profile_r, "--attack-algo", algo,
                 "--num-pois", 2, *extra, options=["--norm"])
    assert result.exit_code == 0, result.output
    assert_result(result.output, reference, algo)


def test_cra_same_as_python2(data, reference):
    result = run(data / "attack", "cra", options=["--norm"])
    assert result.exit_code == 0, result.output
    assert_result(result.output, reference, "cra")


def test_tra_same_as_python2(data, reference, tmp_path):
    result = run(data / "profile", "tra_create", tmp_path)
    assert result.exit_code == 0, result.output
    for name in ("POIs", "covMatrix", "meanMatrix"):
        for b in range(2):
            with open(tmp_path / ("%s_%d" % (name, b)), "rb") as f:
                np.testing.assert_allclose(pickle.load(f),
                                           reference["tra_" + name][b], rtol=1e-6)
    result = run(data / "attack", "tra_attack", tmp_path)
    assert result.exit_code == 0, result.output
    assert_result(result.output, reference, "tra")


def test_attack_can_choose_its_own_pois(data, profile_r):
    # The original passed k_fold and num_pois in the wrong order.
    result = run(data / "attack", "attack", profile_r, "--pois-algo", "r",
                 "--num-pois", 1, "--k-fold", 2, options=["--norm"])
    assert result.exit_code == 0, result.output


def test_num_traces(data, monkeypatch):
    run(data / "attack", "cra", options=["--num-traces", "20"])
    assert len(attack.TRACES) == 19     # one of them is empty
    run(data / "attack", "cra")         # default: as many as possible
    assert len(attack.TRACES) == 59


def test_profile_without_enough_traces(data, tmp_path):
    result = run(data / "profile", "profile", tmp_path, "--variable", "p_xor_k",
                 options=["--num-traces", "50"])
    assert result.exit_code == 1
    assert "Use more traces" in result.output


def test_attack_without_profile(data, tmp_path):
    result = run(data / "attack", "attack", tmp_path)
    assert result.exit_code == 1
    assert "No profile in" in result.output


def test_aes():
    # FIPS-197, appendix B
    assert bytes(attack.aes(bytes.fromhex("3243f6a8885a308d313198a2e0370734"),
                            bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c"))
                 ).hex() == "3925841d02dc09fbdc118597196a0b32"


def test_missing_hel_does_not_lose_the_results(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "python_hel", None)
    assert attack.bruteforce(30) is False
    assert "HEL is not available" in capsys.readouterr().out


def test_bruteforce_calls_hel_with_bytes(monkeypatch):
    # The plaintexts and keys are numpy arrays of int64 once loaded.
    calls = []
    hel = types.SimpleNamespace(
        bruteforce=lambda *args: calls.append(args) or np.ones(1))
    monkeypatch.setitem(sys.modules, "python_hel", types.SimpleNamespace(hel=hel))
    monkeypatch.setattr(attack, "PLAINTEXTS",
                        np.arange(32, dtype=np.int64).reshape(2, 16))
    monkeypatch.setattr(attack, "KEYS", np.arange(16, dtype=np.int64).reshape(1, 16))
    assert attack.bruteforce(30) is True
    _scores, pt1, pt2, ct1, ct2, *_ = calls[0]
    assert list(pt1) == list(range(16)) and list(pt2) == list(range(16, 32))
    assert bytes(ct1).hex() == "0a940bb5416ef045f1c39458c653ea5a"
    assert len(ct2) == 16
