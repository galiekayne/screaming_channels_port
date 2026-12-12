# Screaming Channels Laptop Tooling Modernization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port the Screaming Channels control-laptop tooling (collection + attacks) to Python 3 and replace GNU Radio with a cross-platform SoapySDR capture layer, so it runs on Windows and drives the HackRF Pro and BladeRF.

**Architecture:** Keep the existing module split under `experiments/src/screamingchannels`. The DSP (`analyze`) and attacks (`attack`) become behavior-preserving Python 3 ports. The GNU Radio `GNUradio` class in `reproduce.py` is replaced by a new `sdr` module: an `SDRSource` interface with a live `SoapySource` and a hardware-free `FileSource`, selected by a factory. Capture output stays interleaved `complex64`, so the trace format and configs are unchanged.

**Tech Stack:** Python 3 (3.9+, developed on 3.13), NumPy, SciPy, click, pyserial, matplotlib, SoapySDR (optional, from PothosSDR/system packages), pytest.

**Spec:** `docs/superpowers/specs/2026-12-12-laptop-tooling-modernization-design.md`

## Global Constraints

- Python 3.9+ compatible; verified on 3.13. No remaining Python 2 syntax.
- On-disk trace format unchanged: interleaved `complex64` capture files; per-trace `avg_<name>_<i>.npy`; `pt_<name>.txt` / `key_<name>.txt` as hex lines.
- Config JSON schema unchanged (`firmware` + `collection` sections as in `experiments/config/*.json`).
- Console entry points unchanged: `sc-experiment`, `sc-attack`.
- Attack math unchanged: same key recovered from the same traces as the Python 2 version.
- SoapySDR is optional at runtime: its absence must not break import, attacks, or file-replay — only live capture, which must then raise a clear, actionable error.
- Firmware and the device serial API are fixed contracts; do not change them.
- Commit attribution footer on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` then
  `Claude-Session: https://claude.ai/code/session_01KdCB7W4LuvyBorD9GurCtM`

## Review Focus

- **Python-2 pickled templates** (`tra_templates/*/{POIs,covMatrix,meanMatrix}_*`): must still load under Python 3 + NumPy 2 (`pickle.load(..., encoding="latin1")`). Pinned in Task 4.
- **SoapySDR missing at startup:** `import`ing the package and running `sc-attack` must work with no SoapySDR installed; only live capture fails, with a clear message. Pinned in Task 6.
- **Serial writes must be bytes:** every command/parameter sent to the device must be `bytes`, not `str` (Python 3 pyserial rejects `str`). Pinned in Task 7.
- **Empty / zero-length capture data:** `analyze.extract` must return a zero trace rather than crash (existing guard behavior preserved). Pinned in Task 3.
- **Default serial path absent (Windows `COMx`):** when the default device path does not exist, the tool auto-detects a likely port or errors clearly instead of blindly opening a POSIX path. Pinned in Task 7.

---

### Task 1: Packaging and test scaffolding (Python 3)

**Files:**
- Create: `experiments/src/pyproject.toml`
- Remove: `experiments/src/setup.py` (replaced)
- Create: `experiments/src/tests/__init__.py`
- Create: `experiments/src/tests/test_smoke.py`

**Interfaces:**
- Produces: an installable package `screamingchannels` with console scripts `sc-experiment` (→ `screamingchannels.reproduce:cli`) and `sc-attack` (→ `screamingchannels.attack:cli`); `pytest` discovers tests under `experiments/src/tests`.

- [ ] **Step 1: Write the failing test**

```python
# test_smoke.py
def test_package_importable():
    import screamingchannels
    assert screamingchannels is not None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd experiments/src && python -m pytest tests/test_smoke.py -v`
Expected: FAIL (package not importable / not installed).

- [ ] **Step 3: Write `pyproject.toml`**

Use setuptools build backend. `requires-python = ">=3.9"`. Dependencies: `click`, `numpy`, `scipy`, `pyserial`, `matplotlib`. Optional extra `sdr = ["SoapySDR"]` with a comment that it typically comes from PothosSDR/system packages. `[project.scripts]` for the two entry points. `[tool.setuptools.packages.find]` rooted so `screamingchannels` is found. Delete `setup.py`.

- [ ] **Step 4: Install and run**

Run: `cd experiments/src && pip install -e . && python -m pytest tests/test_smoke.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/pyproject.toml experiments/src/tests/ && git rm experiments/src/setup.py
git commit -m "Replace setup.py with pyproject.toml and add test scaffolding"
```

---

### Task 2: Port `load.py` to Python 3

**Files:**
- Modify: `experiments/src/screamingchannels/load.py`
- Create: `experiments/src/tests/test_load.py`

**Interfaces:**
- Produces:
  - `load_one(filename: str) -> list[int]` — first hex line → byte values.
  - `load_all(filename: str, number: int = 0) -> list[list[int]]` — hex lines → byte values; `number=0` means all.
  - `load_traces(filename: str, number: int, wstart: int = 0, wend: int = 0) -> np.ndarray` — loads `<filename>_<i>.npy`, abs, cross-correlation aligns to first, optionally windows `[wstart:wend]`.

- [ ] **Step 1: Write the failing tests**

```python
# test_load.py
def test_load_one_parses_hex(tmp_path):
    p = tmp_path / "key.txt"; p.write_text("00ff10\n")
    assert load_one(str(p)) == [0, 255, 16]

def test_load_all_number_limit(tmp_path):
    p = tmp_path / "pt.txt"; p.write_text("0001\n0203\n0405\n")
    assert load_all(str(p), number=2) == [[0,1],[2,3]]

def test_load_traces_windows_and_aligns(tmp_path):
    import numpy as np
    for i in range(3):
        np.save(str(tmp_path / f"avg__{i}.npy"), np.arange(10, dtype=np.float32))
    out = load_traces(str(tmp_path / "avg_"), 3, 2, 6)
    assert out.shape == (3, 4)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd experiments/src && python -m pytest tests/test_load.py -v`
Expected: FAIL (`decode('hex')` / Python 2 idioms error under Python 3).

- [ ] **Step 3: Port `load.py`**

Replace `value.decode('hex')` with `bytes.fromhex(value.strip())` and iterate bytes directly (each element is already an `int` in Python 3). Replace `line.decode('hex')` likewise; skip empty trailing lines. Add the missing `import sys`. Keep the alignment/windowing logic numerically identical.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd experiments/src && python -m pytest tests/test_load.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/load.py experiments/src/tests/test_load.py
git commit -m "Port load.py to Python 3"
```

---

### Task 3: Port `analyze.py` to Python 3

**Files:**
- Modify: `experiments/src/screamingchannels/analyze.py`
- Create: `experiments/src/tests/test_analyze.py`

**Interfaces:**
- Consumes: `CollectionConfig`-shaped object (any object with the collection attributes) for `find_starts`/`extract`.
- Produces:
  - `butter_bandpass_filter`, `butter_lowpass_filter`, `butter_highpass_filter` — unchanged signatures.
  - `find_starts(config, signal) -> (starts: np.ndarray, trigger: np.ndarray, average: float)`.
  - `extract(capture_file: str, config, average_file_name=None, plot=False) -> np.ndarray`.

- [ ] **Step 1: Write the failing tests**

Build a tiny config via a namedtuple/SimpleNamespace with the `collection` fields. Write a synthetic `complex64` capture (a few bursts at a band-pass frequency on a quiet background) to a temp file.

```python
# test_analyze.py
def test_bandpass_filter_passband_gain():
    # tone inside band passes, tone far outside is attenuated
    ...

def test_find_starts_detects_bursts():
    starts, trigger, avg = find_starts(cfg, synthetic_signal)
    assert len(starts) >= 1

def test_extract_returns_average_trace(tmp_path):
    out = extract(str(capture_file), cfg)
    assert out.shape == (int(cfg.signal_length * cfg.sampling_rate),)

def test_extract_empty_file_returns_zero_trace(tmp_path):
    # drop_start longer than data -> zero trace, no crash (Review Focus: empty data)
    out = extract(str(empty_capture), cfg_with_template)
    assert (out == 0).all()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd experiments/src && python -m pytest tests/test_analyze.py -v`
Expected: FAIL (`print` statements are syntax errors under Python 3).

- [ ] **Step 3: Port `analyze.py`**

Convert all `print "..."` to `print(...)`. Replace `scipy.fromfile` in `_plot`-style helpers with `np.fromfile`. Keep `np.fromfile(dtype=np.complex64)` reads. Preserve the empty-data and empty-traces zero-trace guards exactly. Do not alter filter orders or the trigger math.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd experiments/src && python -m pytest tests/test_analyze.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/analyze.py experiments/src/tests/test_analyze.py
git commit -m "Port analyze.py to Python 3"
```

---

### Task 4: Port `attack.py` to Python 3 (incl. Python-2 pickle compatibility)

**Files:**
- Modify: `experiments/src/screamingchannels/attack.py`
- Create: `experiments/src/tests/test_attack.py`
- Create: `experiments/src/tests/test_template_compat.py`

**Interfaces:**
- Consumes: `load_all`, `load_one`, `load_traces` (Task 2); `sbox`, `hw`, `intermediate` helpers.
- Produces: click group `cli` with subcommands `cra`, `tra_create`, `tra_attack`; helper `intermediate(pt, keyguess) -> int`; `print_result(bestguess, knownkey, pge)`. Template files loaded with `pickle.load(fp, encoding="latin1")`.

- [ ] **Step 1: Write the failing tests**

Synthetic traces with a known 16-byte key: each trace point leaks `HW(sbox[pt ^ key])` plus small noise, so both attacks must recover the key. Generate plaintexts, build traces, write `pt_/key_/avg_*` into a temp dir in the on-disk format, and invoke the attack functions (refactor the attack bodies so the math is callable without click, or drive via `click.testing.CliRunner`).

```python
# test_attack.py
def test_intermediate_matches_sbox():
    assert intermediate(0x00, 0x00) == 0x63

def test_cra_recovers_known_key(tmp_path):
    # build synthetic leaky traces; run CRA; assert bestguess == known key
    ...

def test_tra_create_then_attack_recovers_key(tmp_path):
    # create template on one synthetic set, attack a second set; assert full recovery
    ...
```

```python
# test_template_compat.py  (Review Focus: Python-2 pickled templates)
def test_shipped_py2_templates_load():
    import pickle, glob, os
    base = ".../experiments/tra_templates/template_anechoic_10m_080618"
    for f in glob.glob(os.path.join(base, "POIs_*")):
        with open(f, "rb") as fp:
            assert pickle.load(fp, encoding="latin1") is not None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd experiments/src && python -m pytest tests/test_attack.py tests/test_template_compat.py -v`
Expected: FAIL (`print` statements / `pickle.load` without encoding fails on Python-2 pickles).

- [ ] **Step 3: Port `attack.py`**

Convert `print "..."` (including trailing-comma same-line prints) to `print(...)`; replicate the old spacing with `end=""`/`sep` where the README output format matters. Change `from load import ...` to `from .load import ...` (package-relative). Add `encoding="latin1"` to every `pickle.load`. Ensure integer/float division matches intent (`np.log`, `np.sqrt` already float). Keep `multivariate_normal`, SOAD/POI logic, and CRA correlation identical. Refactor each attack's numeric core into a plain function the tests can call, with the click command as a thin wrapper.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd experiments/src && python -m pytest tests/test_attack.py tests/test_template_compat.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/attack.py experiments/src/tests/test_attack.py experiments/src/tests/test_template_compat.py
git commit -m "Port attack.py to Python 3 with Python-2 template compatibility"
```

---

### Task 5: Port `sc2daredevil.py` to Python 3

**Files:**
- Modify: `experiments/src/screamingchannels/sc2daredevil.py`
- Create: `experiments/src/tests/test_sc2daredevil.py`

**Interfaces:**
- Consumes: `load_traces`, `load_all` (Task 2).
- Produces: `main(trace_directory: str, trace_name: str, number: int) -> None` writing `tracefile` (packed floats) and `plaintext` (packed bytes).

- [ ] **Step 1: Write the failing test**

```python
# test_sc2daredevil.py
def test_main_writes_tracefile_and_plaintext(tmp_path, monkeypatch):
    # seed pt_/avg_ files, run main from tmp cwd, assert both files exist and sizes match shapes
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd experiments/src && python -m pytest tests/test_sc2daredevil.py -v`
Expected: FAIL (import `from load` / Python 2 relative import).

- [ ] **Step 3: Port `sc2daredevil.py`**

Change `from load import ...` to `from .load import ...` (and provide a small CLI guard that still works when run as a script). Keep `struct.pack` output byte-for-byte. `print()` is already Python 3.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd experiments/src && python -m pytest tests/test_sc2daredevil.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/sc2daredevil.py experiments/src/tests/test_sc2daredevil.py
git commit -m "Port sc2daredevil.py to Python 3"
```

---

### Task 6: New `sdr` module — SoapySDR abstraction + file replay

**Files:**
- Create: `experiments/src/screamingchannels/sdr.py`
- Create: `experiments/src/tests/test_sdr.py`

**Interfaces:**
- Produces:
  - `class SDRSource` (ABC): `start()`, `stop()`, `read(into_file: str)` / streaming to a capture file, `close()`, context-manager support (`__enter__`/`__exit__`).
  - `class FileSource(SDRSource)` — replays an existing `complex64` capture file into the output capture file (no hardware); used for tests and `--radio=file`.
  - `class SoapySource(SDRSource)` — opens a Soapy device, sets center freq / sample rate / gains / bandwidth, streams `CF32` into the capture file. Importing `sdr` must not require SoapySDR; `SoapySource.__init__` raises `SDRUnavailableError` with install guidance if SoapySDR is not importable.
  - `make_source(radio: str, frequency: float, sampling_rate: float, outfile: str, config: dict | None = None) -> SDRSource` — maps `"HackRF" | "bladeRF" | "USRP" | "USRP_mini" | "file"` to the right driver args (HackRF/bladeRF/USRP via Soapy `driver=`; `file` via `FileSource`).
- Consumes: nothing from other tasks.

- [ ] **Step 1: Write the failing tests**

```python
# test_sdr.py
def test_make_source_file(tmp_path):
    src = make_source("file", 2.4e9, 5e6, str(tmp_path/"out"), {"replay_file": str(infile)})
    assert isinstance(src, FileSource)

def test_filesource_replays_complex64(tmp_path):
    # write known complex64 infile; run FileSource start/stop; assert outfile bytes == infile bytes
    ...

def test_soapysource_without_soapy_raises_clear_error(monkeypatch):
    # simulate SoapySDR missing -> SoapySource(...) raises SDRUnavailableError mentioning PothosSDR
    ...

def test_sdr_module_imports_without_soapy(monkeypatch):
    # Review Focus: import must not require SoapySDR
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd experiments/src && python -m pytest tests/test_sdr.py -v`
Expected: FAIL (module/classes not defined).

- [ ] **Step 3: Implement `sdr.py`**

Guard the SoapySDR import (`try: import SoapySDR ... except ImportError: SoapySDR = None`). `FileSource` copies the replay file to the capture file (chunked) so `analyze.extract` sees identical bytes. `SoapySource` uses `device.setupStream(SOAPY_SDR_RX, "CF32")`, `activateStream`, loops `readStream` into a buffer, appends `complex64` to the capture file until `stop()`, then `deactivateStream`/`closeStream`. Map gains from `config` with per-driver defaults seeded from the old osmosdr values (HackRF: LNA/VGA/AMP ≈ old `if_gain=44`, `bb_gain=40`, bandwidth `3e6`; USRP: `gain=40`, antenna `TX/RX`). Keep the streaming loop in a background thread so `start()`/`stop()` mirror the old GNU Radio lifecycle.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd experiments/src && python -m pytest tests/test_sdr.py -v`
Expected: PASS (SoapySource live path not exercised without hardware; its error path is).

- [ ] **Step 5: Commit**

```bash
git add experiments/src/screamingchannels/sdr.py experiments/src/tests/test_sdr.py
git commit -m "Add SoapySDR-based SDR abstraction with file-replay source"
```

---

### Task 7: Rewrite `reproduce.py` capture on the SDR layer (Python 3, cross-platform)

**Files:**
- Modify: `experiments/src/screamingchannels/reproduce.py`
- Create: `experiments/src/tests/test_reproduce.py`

**Interfaces:**
- Consumes: `make_source` / `SDRSource` (Task 6); `analyze.extract` (Task 3).
- Produces: click group `cli` with `collect` (and the existing helper commands) working on Python 3; `_encode_for_device(data: bytes) -> bytes`; a serial-port resolver `resolve_device(requested: str) -> str` (auto-detect when the requested path is absent).

- [ ] **Step 1: Write the failing tests**

```python
# test_reproduce.py
def test_encode_for_device_is_bytes():
    out = _encode_for_device(b"\x00\x01\xff")
    assert isinstance(out, bytes) and out == b"0 1 255"   # Review Focus: bytes to serial

def test_config_parses_backward_compatible(tmp_path):
    # load example_collection_attack.json -> CollectionConfig/FirmwareConfig build without error
    ...

def test_resolve_device_falls_back_when_missing(monkeypatch):
    # requested path absent + one candidate port present -> returns candidate (Review Focus: COMx)
    ...

def test_collect_uses_file_source(tmp_path, monkeypatch):
    # with --radio=file and a stubbed serial, collect runs end-to-end producing avg_*.npy
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd experiments/src && python -m pytest tests/test_reproduce.py -v`
Expected: FAIL (`print` statements / GNU Radio import error / functions not defined).

- [ ] **Step 3: Rewrite `reproduce.py`**

Remove `from gnuradio import ...` and `import osmosdr`; delete the `GNUradio` class. Replace its uses in `collect`/`cw_with_regswitch`/`hwencryption`/`create_waterfall` with `make_source(...)` and `start()/stop()` on the returned source. Convert all `print "..."` to `print(...)`. Make `_encode_for_device` take/return `bytes` and send `bytes` to `ser.write` everywhere; encode command strings (`'n%d\r\n'` etc.) to bytes. Replace `p.encode('hex')` with `binascii.hexlify(p).decode()`. Add `resolve_device` using `serial.tools.list_ports` and call it in `_open_serial_port`. Keep `--radio` choices but route through the `sdr` factory; keep config parsing and the trace-writing path identical. Guard `ykushcmd` calls so they are optional and non-fatal off-Linux.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd experiments/src && python -m pytest tests/test_reproduce.py -v`
Expected: PASS.

- [ ] **Step 5: Full suite + commit**

Run: `cd experiments/src && python -m pytest -v`
Expected: all PASS.

```bash
git add experiments/src/screamingchannels/reproduce.py experiments/src/tests/test_reproduce.py
git commit -m "Replace GNU Radio capture with SoapySDR layer; make reproduce.py cross-platform"
```

---

### Task 8: Documentation update (README + install)

**Files:**
- Modify: `README.md`
- Modify: `experiments/README.md`

**Interfaces:** none (docs only).

- [ ] **Step 1: Update install/usage docs**

Replace Python 2 / `setup.py` instructions with `pip install -e experiments/src` on Python 3. Replace the GNU Radio prerequisites with SoapySDR install guidance: Windows via the PothosSDR bundle; Linux via `soapysdr-tools` + `soapysdr-module-{hackrf,bladerf,uhd}`. Document `--radio=file` for hardware-free replay. Note that the HackRF Pro and BladeRF are driven through SoapySDR, and that firmware is unchanged. Keep the collection/attack walkthroughs, updating command examples to Python 3.

- [ ] **Step 2: Verify commands referenced exist**

Run: `cd experiments/src && sc-attack --help && sc-experiment --help`
Expected: both print help without error.

- [ ] **Step 3: Commit**

```bash
git add README.md experiments/README.md
git commit -m "Update docs for Python 3 / SoapySDR / Windows"
```

---

## Notes for the executor

- Run tests from `experiments/src` so the package and `tests/` are both on the path.
- The live `SoapySource` RX path cannot be verified in CI (no SDR attached). It is exercised only for its construction/error behavior; real capture is verified by the user on Windows with the HackRF Pro / BladeRF. Keep that path simple and obvious.
- When porting, change behavior only where Python 3 or cross-platform support requires it; the attacks must recover the same keys.
