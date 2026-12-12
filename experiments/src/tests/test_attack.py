import numpy as np

from screamingchannels import attack
from screamingchannels.attack import sbox, hw, intermediate


def _leaky_traces(key, n, seed, length=16, scale=1.0, noise=0.1):
    """Synthetic traces: sample b leaks HW(sbox[pt[b] ^ key[b]]) + noise."""
    rng = np.random.default_rng(seed)
    pts, traces = [], []
    for _ in range(n):
        pt = [int(x) for x in rng.integers(0, 256, size=16)]
        tr = noise * rng.standard_normal(length)
        for b in range(len(key)):
            tr[b] += scale * hw[sbox[pt[b] ^ key[b]]]
        pts.append(pt)
        traces.append(tr)
    return np.asarray(traces), pts


def test_intermediate_matches_sbox():
    assert intermediate(0x00, 0x00) == 0x63


def test_cra_recovers_known_key():
    key = [0x2b, 0x7e, 0x15, 0x16]
    traces, pts = _leaky_traces(key, n=300, seed=1)
    bestguess, pge, _ = attack.cra_core(traces, pts, key, num_key_bytes=4)
    assert bestguess[:4] == key
    assert pge[:4] == [0, 0, 0, 0]


def test_tra_create_then_attack_recovers_key(tmp_path):
    key = [0x2b, 0x7e]
    tpl_traces, tpl_pts = _leaky_traces(key, n=6000, seed=2)
    atk_traces, atk_pts = _leaky_traces(key, n=120, seed=3)
    tdir = tmp_path / "tpl"
    attack.tra_create_core(tpl_traces, tpl_pts, [key], str(tdir),
                           num_key_bytes=2, num_pois=1, poi_spacing=1)
    bestguess, pge = attack.tra_attack_core(atk_traces, atk_pts, key, str(tdir),
                                            num_key_bytes=2)
    assert bestguess[:2] == key
