# Automation / SNR / Plot / Fixed-Key Features Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port four tools from the `Screaming-Channels` fork into `screaming_channels_port` (Python 3): a fixed key/plaintext collection mode (CLI hex + file), an SNR comparison tool, a trace plotter, and a power-sweep automation harness adapted to the port's `cra`/`tra` attacks.

**Architecture:** Add features to the existing Python 3 package. Factor pure, testable cores (fixed-value resolution, SNR math, automation argv builders, plot loading) out of their side-effecting shells (serial, matplotlib `show`, `subprocess`). New console entry points `sc-snr` and `sc-automate`. Reuse the port's `load.py`, `analyze.py`, `sdr.py` and the `avg_`/`pt_`/`key_` formats unchanged.

**Tech Stack:** Python 3, NumPy, click, pyserial, matplotlib, pytest.

**Spec:** `docs/superpowers/specs/2026-12-13-automation-snr-plot-fixedkey-design.md`

## Global Constraints

- Python 3.9+ (verified on 3.13); no Python 2 idioms.
- Build on branch `claude/wonderful-dirac-tkxayh` (extends PR #1).
- Reuse existing formats: `avg_<name>_<i>.npy`, `pt_<name>.txt` / `key_<name>.txt` as hex lines; config JSON schema (add only `fixed_plaintext`, via `setdefault`).
- Fixed-value precedence per value: **file > hex > random**. A fixed file/hex holds one 16-byte value as 32 hex chars. Supplying a fixed source for a value makes that value fixed regardless of the config flag; the config flag alone (no CLI/file value) means fixed with a value randomized once.
- Automation's attack step uses the port's CLI (`cra` / `tra_attack`), never pcc/pdf/profiles. `sudo` and sysfs USB reset are Linux+root only, guarded to no-op with a warning elsewhere.
- Commit footer on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` then
  `Claude-Session: https://claude.ai/code/session_01KdCB7W4LuvyBorD9GurCtM`

## Review Focus

- **Fixed-value file malformed** (wrong length, bad hex, trailing whitespace): must raise a clear error, never send a silently-wrong key. Pinned in Task 1.
- **Fixed source vs config flag mismatch** (`--fixed-key` given while config `fixed_key` false): supplying a value makes it fixed; must not randomize. Pinned in Task 1.
- **SNR with <2 populated HW classes** (too few traces / no plaintext variation): `compute_snr` returns zeros + warning, not a crash. Pinned in Task 3.
- **Automation `tra` attack selected without a template dir**: must error/skip clearly, not emit a broken command. Pinned in Task 4.
- **plot_trace given a missing file**: clear error, not a raw traceback. Pinned in Task 2.

---

### Task 1: Fixed key / plaintext in `collect`

**Files:**
- Modify: `experiments/src/screamingchannels/reproduce.py`
- Test: `experiments/src/tests/test_fixed_input.py`

**Interfaces:**
- Consumes: `make_source` (file replay), `analyze.extract` (existing).
- Produces:
  - `resolve_fixed_value(hex_opt: str|None, file_opt: str|None) -> bytes|None` — returns a 16-byte value from `file_opt` (hex in file) if given, else from `hex_opt`, else `None`; raises `click.UsageError` on wrong length / bad hex.
  - `FirmwareConfig` gains field `fixed_plaintext` (bool).
  - `collect` gains options `--fixed-key`, `--fixed-plaintext` (32-hex), `--key-file`, `--plaintext-file` (paths).

- [ ] **Step 1: Write the failing tests**

```python
# test_fixed_input.py
def test_resolve_prefers_file_over_hex(tmp_path):
    p = tmp_path / "k.hex"; p.write_text("00112233445566778899aabbccddeeff\n")
    out = reproduce.resolve_fixed_value("ffffffffffffffffffffffffffffffff", str(p))
    assert out == bytes.fromhex("00112233445566778899aabbccddeeff")

def test_resolve_hex_when_no_file():
    out = reproduce.resolve_fixed_value("00112233445566778899aabbccddeeff", None)
    assert out == bytes.fromhex("00112233445566778899aabbccddeeff")

def test_resolve_none_when_neither():
    assert reproduce.resolve_fixed_value(None, None) is None

def test_resolve_bad_length_raises():
    import click, pytest
    with pytest.raises(click.UsageError):
        reproduce.resolve_fixed_value("abcd", None)

def test_resolve_bad_file_hex_raises(tmp_path):
    import click, pytest
    p = tmp_path / "k.hex"; p.write_text("nothex")
    with pytest.raises(click.UsageError):
        reproduce.resolve_fixed_value(None, str(p))

def test_collect_fixed_key_and_plaintext_from_file(tmp_path, monkeypatch):
    # --radio=file replay + stubbed serial (reuse _FakeSerial from test_reproduce),
    # --fixed-key via hex, --fixed-plaintext via file; assert pt_ and key_ files
    # each contain exactly one hex line and an avg_*.npy is written.
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd experiments/src && python -m pytest tests/test_fixed_input.py -v`
Expected: FAIL (`resolve_fixed_value` undefined; options absent).

- [ ] **Step 3: Implement**

Add `fixed_plaintext` to `FirmwareConfig` and `cfg_dict["firmware"].setdefault('fixed_plaintext', False)`. Add the four `collect` options. Implement `resolve_fixed_value` (read file text, `.strip()`, `bytes.fromhex`, assert length 16 else `click.UsageError`). In `collect`: compute `user_key = resolve_fixed_value(fixed_key_hex, key_file)` and `user_plaintext = resolve_fixed_value(...)`; if a value is returned, mark that value fixed and use it (one-element list); otherwise fall back to the config flag (random once) or per-point random. Send plaintext once before the loop when fixed, as the key already is.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd experiments/src && python -m pytest tests/test_fixed_input.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/reproduce.py experiments/src/tests/test_fixed_input.py
git commit -m "Add fixed key/plaintext collection (CLI hex + file)"
```

---

### Task 2: `plot_trace.py`

**Files:**
- Create: `experiments/plot_trace.py`
- Test: `experiments/src/tests/test_plot_trace.py`

**Interfaces:**
- Produces: `traces_for_plot(files: list[str]) -> list[tuple[str, np.ndarray]]` — loads each `.npy`, returns `(filename, abs(trace))`; raises `FileNotFoundError` with the path for a missing file.

- [ ] **Step 1: Write the failing test**

```python
# test_plot_trace.py  (import the script by path via importlib)
def test_traces_for_plot_loads(tmp_path):
    np.save(str(tmp_path/"a.npy"), np.array([-1, 2, -3], dtype=np.float32))
    out = plot_trace.traces_for_plot([str(tmp_path/"a.npy")])
    assert out[0][0].endswith("a.npy")
    assert np.array_equal(out[0][1], np.abs(np.array([-1, 2, -3], dtype=np.float32)))

def test_traces_for_plot_missing_file_errors(tmp_path):
    import pytest
    with pytest.raises(FileNotFoundError):
        plot_trace.traces_for_plot([str(tmp_path/"nope.npy")])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd experiments/src && python -m pytest tests/test_plot_trace.py -v`
Expected: FAIL (module/function absent).

- [ ] **Step 3: Implement `experiments/plot_trace.py`**

Python 3 script. `traces_for_plot(files)` checks `os.path.exists` (raise `FileNotFoundError(f)` if missing), loads `np.load`, returns `(f, np.absolute(trace))`. `__main__` parses `sys.argv[1:]`, calls it, plots each with `plt.plot(arr, label=f)`, legend when >1, `plt.show()`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd experiments/src && python -m pytest tests/test_plot_trace.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/plot_trace.py experiments/src/tests/test_plot_trace.py
git commit -m "Add plot_trace.py trace plotter"
```

---

### Task 3: SNR comparison tool (`sc-snr`)

**Files:**
- Create: `experiments/src/screamingchannels/snr_compare.py`
- Modify: `experiments/src/pyproject.toml` (add `sc-snr` entry point)
- Test: `experiments/src/tests/test_snr.py`

**Interfaces:**
- Consumes: `load_all`, `load_one`, `load_traces` (existing `load.py`).
- Produces:
  - `compute_snr(traces, plaintexts, key_byte, byte_index) -> np.ndarray` — HW-partitioned SNR per sample; zeros + warning if <2 HW classes populated.
  - `compute_waveform_snr(traces) -> np.ndarray` — mean²/variance per sample.
  - `compute_known_key_correlation(traces, plaintexts, key_byte, byte_index) -> np.ndarray` — abs Pearson corr vs HW hypothesis.
  - click command `main` (entry `sc-snr`).

- [ ] **Step 1: Write the failing tests**

```python
# test_snr.py  — reuse a leaky-trace generator (sample b leaks HW(sbox[pt[b]^key[b]]))
def test_compute_snr_peaks_at_leaking_sample():
    snr = snr_compare.compute_snr(traces, pts, key[0], 0)
    assert np.argmax(snr) == 0

def test_compute_snr_few_classes_returns_zeros():
    # all identical plaintext -> <2 HW classes -> zeros, no crash
    out = snr_compare.compute_snr(traces_same_pt, same_pts, key[0], 0)
    assert (out == 0).all()

def test_compute_waveform_snr_shape():
    out = snr_compare.compute_waveform_snr(traces)
    assert out.shape == (traces.shape[1],)

def test_known_key_correlation_peaks_at_leak():
    corr = snr_compare.compute_known_key_correlation(traces, pts, key[0], 0)
    assert np.argmax(corr) == 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd experiments/src && python -m pytest tests/test_snr.py -v`
Expected: FAIL (module absent).

- [ ] **Step 3: Implement**

Port `snr_compare.py` from the other repo verbatim in logic (sbox table, the three compute functions, `load_dataset`, the click `main` with its options `--data-path/-2`, `--key-file/-2`, labels, `--num-traces`, `--start-point`, `--end-point`, `--byte-index`, `--all-bytes`, `--save`, `--waveform`, plotting helpers). Change the import to `from .load import ...` with a script fallback. Add `sc-snr = "screamingchannels.snr_compare:main"` to `[project.scripts]`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd experiments/src && python -m pytest tests/test_snr.py -v && pip install -e . >/dev/null && sc-snr --help >/dev/null && echo OK`
Expected: PASS and `OK`.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/snr_compare.py experiments/src/pyproject.toml experiments/src/tests/test_snr.py
git commit -m "Add sc-snr SNR comparison tool"
```

---

### Task 4: Automation harness (`sc-automate`)

**Files:**
- Create: `experiments/src/screamingchannels/automation.py`
- Modify: `experiments/src/pyproject.toml` (add `sc-automate` entry point)
- Test: `experiments/src/tests/test_automation.py`

**Interfaces:**
- Produces:
  - `build_collect_cmd(radio, device, config_file, collection_dir, plot=True, fixed_key=None) -> list[str]` — argv for `sc-experiment … collect …`.
  - `build_attack_cmd(data_path, num_traces, start_point, end_point, algo="cra", template_dir=None) -> list[str]` — argv for the port's `sc-attack`; `algo="cra"` → `… cra`; `algo="tra"` requires `template_dir` → `… tra_attack <template_dir>`, else raises `ValueError`.
  - `get_available_traces(collection_dir) -> int` — count `avg_*.npy`.
  - `usb_reset_dut(device)` — Linux+root only; warns and no-ops otherwise.

- [ ] **Step 1: Write the failing tests**

```python
# test_automation.py
def test_build_collect_cmd_basic():
    cmd = automation.build_collect_cmd("USRP_mini", "/dev/ttyACM0", "c.json", "out/")
    assert "sc-experiment" in cmd and "collect" in cmd and "out/" in cmd

def test_build_collect_cmd_fixed_key():
    cmd = automation.build_collect_cmd("HackRF", "/dev/x", "c.json", "o/", fixed_key="ab"*16)
    assert f"--fixed-key={'ab'*16}" in cmd

def test_build_attack_cmd_cra():
    cmd = automation.build_attack_cmd("out/", 1000, 0, 500, algo="cra")
    assert cmd[-1] == "cra" and "--num-traces=1000" in cmd

def test_build_attack_cmd_tra_requires_template():
    import pytest
    with pytest.raises(ValueError):
        automation.build_attack_cmd("out/", 1000, 0, 0, algo="tra", template_dir=None)

def test_build_attack_cmd_tra_with_template():
    cmd = automation.build_attack_cmd("out/", 0, 0, 0, algo="tra", template_dir="tpl/")
    assert "tra_attack" in cmd and "tpl/" in cmd

def test_get_available_traces(tmp_path):
    for i in range(3): (tmp_path/f"avg__{i}.npy").write_bytes(b"x")
    assert automation.get_available_traces(str(tmp_path)+"/") == 3
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd experiments/src && python -m pytest tests/test_automation.py -v`
Expected: FAIL (module absent).

- [ ] **Step 3: Implement**

Port `automation.py`, keeping its configurable-at-top constants and `main()` sweep (power levels → collect → attack grid → progress log), but: build commands via `build_collect_cmd` / `build_attack_cmd` (port CLI, no `--norm`/pcc/pdf); default `algo="cra"`; guard `usb_reset_dut` and `sudo` to Linux+root (detect `os.geteuid`/`platform.system`, warn+skip otherwise). Expose `main` as a click command or `def main()` with `if __name__`; add `sc-automate = "screamingchannels.automation:main"` to `[project.scripts]`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd experiments/src && python -m pytest tests/test_automation.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/automation.py experiments/src/pyproject.toml experiments/src/tests/test_automation.py
git commit -m "Add sc-automate power-sweep automation (adapted to cra/tra)"
```

---

### Task 5: Automation compare (cra vs tra)

**Files:**
- Create: `experiments/src/screamingchannels/automation_compare.py`
- Test: `experiments/src/tests/test_automation_compare.py`

**Interfaces:**
- Consumes: `build_collect_cmd`, `build_attack_cmd`, `get_available_traces` (Task 4).
- Produces: `attack_cmds_for_run(data_path, num_traces, start_point, end_point, template_dir=None) -> list[list[str]]` — one `cra` argv, plus a `tra_attack` argv when `template_dir` is given; never a pcc/pdf command.

- [ ] **Step 1: Write the failing test**

```python
# test_automation_compare.py
def test_compare_cra_only_without_template():
    cmds = automation_compare.attack_cmds_for_run("o/", 1000, 0, 0)
    assert len(cmds) == 1 and cmds[0][-1] == "cra"

def test_compare_cra_and_tra_with_template():
    cmds = automation_compare.attack_cmds_for_run("o/", 1000, 0, 0, template_dir="t/")
    algos = [c[-1] if c[-1]=="cra" else "tra" for c in cmds]
    assert "cra" in [c[-1] for c in cmds] and any("tra_attack" in c for c in cmds)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd experiments/src && python -m pytest tests/test_automation_compare.py -v`
Expected: FAIL (module absent).

- [ ] **Step 3: Implement**

Port `automation_compare.py` adapted: `attack_cmds_for_run` returns `[build_attack_cmd(..., algo="cra")]`, plus `build_attack_cmd(..., algo="tra", template_dir=...)` when a template is configured. `main()` collects N runs then attacks each with those commands; reuse Task 4 helpers. Keep config-at-top.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd experiments/src && python -m pytest tests/test_automation_compare.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/automation_compare.py experiments/src/tests/test_automation_compare.py
git commit -m "Add automation_compare (cra vs tra on identical traces)"
```

---

### Task 6: Docs

**Files:**
- Modify: `experiments/README.md`

- [ ] **Step 1: Document the new tools**

Add short sections: fixed key/plaintext (`--fixed-key`/`--fixed-plaintext` hex and `--key-file`/`--plaintext-file`, precedence file>hex>random), `sc-snr` (with the example invocations), `plot_trace.py`, and `sc-automate` (note: adapted to `cra`/`tra`, and `sudo`/USB-reset are Linux-only).

- [ ] **Step 2: Verify commands exist**

Run: `cd experiments/src && pip install -e . >/dev/null && sc-snr --help >/dev/null && sc-automate --help >/dev/null && echo OK`
Expected: `OK`.

- [ ] **Step 3: Commit**

```bash
git add experiments/README.md
git commit -m "Document automation, SNR, plot, and fixed-key features"
```

---

## Notes for the executor

- Run tests from `experiments/src`. Reuse the leaky-trace generator pattern from `tests/test_attack.py` and `_FakeSerial` from `tests/test_reproduce.py`.
- `sc-automate`'s subprocess sweep, USB reset, and matplotlib `show` are not run in tests — only the pure builders and counters. Real sweeps are user-run on hardware.
- Change behavior only where Python 3 / the port's CLI requires; keep ported logic faithful to the other repo.
