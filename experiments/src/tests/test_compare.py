import numpy as np
import pytest
from click.testing import CliRunner
from matplotlib import pyplot as plt

from screamingchannels import compare


def _profile(folder, seed, shift):
    rng = np.random.default_rng(seed)
    folder.mkdir()
    model = np.random.default_rng(0).normal(size=(2, 9, 1))
    values = {"POIS": np.full((2, 1), 10 + shift), "PROFILE_RS": rng.random((2, 50)),
              "PROFILE_RZS": rng.random((2, 50)), "PROFILE_MEANS": 3 * model + seed,
              "PROFILE_STDS": np.ones((2, 9, 1)), "PROFILE_COVS": np.ones((2, 9, 1, 1)),
              "PROFILE_MEAN_TRACE": rng.random(50)}
    for name, value in values.items():
        np.save(folder / (name + ".npy"), value)
    return str(folder)


@pytest.mark.parametrize("options", [[], ["--plot", "--align", "--remove-dc"]])
def test_compare(tmp_path, monkeypatch, options):
    plt.switch_backend("Agg")
    dirs = [_profile(tmp_path / str(i), i, 5 * i) for i in range(3)]
    result = CliRunner().invoke(compare.cli, [
        "--num-key-bytes", "2", "--template-dir-3", dirs[2], *options,
        dirs[0], dirs[1], "compare"])
    assert result.exit_code == 0, result.output
    # same leakage model, different offset
    assert "POI  0, BYTE  1, COR 1.00" in result.output
