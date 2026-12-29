from importlib.metadata import entry_points


def test_package_importable():
    import screamingchannels
    assert screamingchannels is not None


def test_console_scripts_registered():
    scripts = {ep.name for ep in entry_points(group="console_scripts")}
    assert {"sc-experiment", "sc-attack", "sc-snr", "sc-compare", "sc-automate",
            "sc-automate-compare"} <= scripts
