import os
import struct

import numpy as np

from screamingchannels import sc2daredevil


def test_main_writes_tracefile_and_plaintext(tmp_path, monkeypatch):
    number = 5
    trace_len = 8
    # seed plaintext file (hex lines) and avg_*.npy trace files
    with open(tmp_path / "pt_.txt", "w") as f:
        f.write("\n".join("%032x" % i for i in range(number)))
    (tmp_path / "key_.txt").write_text("00" * 16)
    for i in range(number):
        np.save(str(tmp_path / f"avg__{i}.npy"),
                np.arange(trace_len, dtype=np.float32) + i)

    monkeypatch.chdir(tmp_path)
    sc2daredevil.main(str(tmp_path), "", number)

    assert os.path.exists("tracefile")
    assert os.path.exists("plaintext")
    # tracefile: number * trace_len float32 values
    assert os.path.getsize("tracefile") == number * trace_len * struct.calcsize("f")
    # plaintext: number * 16 bytes
    assert os.path.getsize("plaintext") == number * 16 * struct.calcsize("B")
