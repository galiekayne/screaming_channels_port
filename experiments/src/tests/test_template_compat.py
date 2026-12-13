import glob
import os
import pickle

BASE = os.path.join(os.path.dirname(__file__), "..", "..",
                    "tra_templates", "template_anechoic_10m_080618")


def test_shipped_py2_templates_load():
    files = glob.glob(os.path.join(BASE, "POIs_*"))
    assert files, "no shipped template files found"
    for f in files:
        with open(f, "rb") as fp:
            assert pickle.load(fp, encoding="latin1") is not None
