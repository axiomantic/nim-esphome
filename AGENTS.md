# AGENTS.md - Developer & Agent Guide for nim-esphome

This document defines architecture invariants, development conventions, and interop patterns for human contributors and AI agents working on `nim-esphome`.

---

## 1. Project Purpose & Architecture

`nim-esphome` provides high-level, type-safe Nim bindings, embedded domain-specific languages (DSLs), and runtime utilities for ESPHome devices:
- **`src/nim_esphome/`**: Core library modules.
  - `i2c.nim`: High-efficiency hardware I2C bus transactions.
  - `gpio.nim`: Hardware GPIO pin configuration and interrupt handling.
  - `dsp.nim`: Real-time embedded audio DSP (compression, limiting, makeup gain).
  - `entities.nim`: Typed Home Assistant entity declarations (sensors, binary sensors, switches, selects).
  - `preferences.nim`: Non-volatile flash storage persistence.
  - `dsl/`: Declarative DSL engines (`actions.nim`, `satellite.nim`, `installer.nim`, `surface.nim`, `dashboard.nim`).
- **`components/nim/`**: Minimal C++ runtime bridge for PlatformIO and ESP-IDF compilation.
- **`tests/`**: Unit and regression test suites for all pure Nim modules.

---

## 1.5. Canonical Commands (`just`)

| Task | Command | Notes |
|---|---|---|
| Setup | `just setup` | Installs project dependencies |
| Run tests | `just test` | Discovers and runs all test files via bounded `nimble test` |
| Fast unit tests | `just test-fast` | Bundles pure unit suites (`tests/unit/` or non-`*_integration.nim`) into one binary |
| Build C archive | `just build-c-archive` | Builds content-addressed static C archive reused across workspaces |
| Lint | `just lint` | Runs `nimble check` |
| Auto-format | `just fmt` | Runs `nph .` (in-place) |

---

## 2. Invariants & Implementation Standards

### A. Nim-First Policy
- All driver logic, peripherals, domain logic, DSP, and features must be implemented in **Nim**.
- Do not introduce custom C++ code into this repository. The only permitted C++ is the existing `components/nim/` bridge (`nim_component.cpp`, `nim_component.h`, `nim_esphome_bridge.h`) which connects ESPHome's component lifecycle to Nim.

### B. Wrapping C/C++ Libraries with headerkit
- When interfacing with ESPHome C++ classes or third-party ESP-IDF C headers, use `headerkit` (`pip install headerkit`) to parse the C/C++ headers and generate Nim FFI bindings automatically.
- Avoid writing brittle, unverified manual `{.importcpp.}` or `{.importc.}` definitions by hand when a header is available.

### C. Zero Emojis Invariant
- Never use emojis anywhere in the codebase: no emojis in documentation, markdown files, code comments, commit messages, or pull request descriptions. Keep all language clear, technical, and human.

### D. Embedded Performance & Memory Safety
- Voice and sensor processing loops run on microcontrollers (ESP32-S3) with strict timing and memory limits.
- Avoid heap allocations (`alloc`, dynamic seq growth) inside real-time callbacks and DSP processing loops.
- Use Nim's ARC memory management (`--mm:arc`), pointer slicing, and unchecked arrays for high-throughput streaming.

### E. Test-Driven Development & Anti-Green-Mirage
- Every new module or algorithm must be accompanied by unit tests in `tests/`.
- Verify every test against "green mirages": deliberately mutate code or conditions to ensure the test fails with clear diagnostics before marking it green.

### F. Commit and Push Invariant
- All changes must be committed and pushed once reviewed. Implementations and fixes are never left uncommitted in the working tree or unpushed to the remote repository. Always rebase on the latest remote before pushing.

---

## 3. Verification Commands

Before committing changes:

- **src layout:** importable code lives under `src/nim_esphome.nim` (single-file) or `src/nim_esphome/` (multi-file).
- **Testing:** stdlib `unittest` discovered via `just test`.
- **Bounded test suites:** every Nim test task routes through `runSuite` in `nim_esphome.nimble`, which runs each compiled suite under GNU `timeout --kill-after=10 <secs>` (default 300s) with stdin from the null device. Never add raw `nim c -r` / `nim r` calls to test tasks. Give heavy suites an explicit budget (`runSuite(file, timeoutSec = 600)`). `NIM_ESPHOME_TEST_TIMEOUT=<secs>` overrides the budget; `=0` is the only opt-out and is for local debugging only. Without GNU `timeout`/`gtimeout` (stock macOS, Windows) the runner falls back to the portable `scripts/bounded_run.nim` (compiled once into `nimcache/tools/`), so suites stay bounded with no extra installs; `NIM_ESPHOME_FORCE_PORTABLE_TIMEOUT=1` forces that fallback (used to test it where GNU `timeout` exists). The task only refuses to run if that helper fails to compile.
- **Fast bundled unit tests (`just test-fast` / `nimble testFast`):** place pure unit suites under `tests/unit/t*.nim` (or mark heavy integration suites as `tests/*_integration.nim`). `just test-fast` compiles matching unit suites into one binary under `nimcache/megatest.nim` with the same wall-clock timeout, while `just test` runs every suite individually.
- **Cross-workspace compiler caching:** `config.nims`, `.envrc`, and CMake apply `-ffile-prefix-map` (mapping the physical checkout root to `/nim_esphome`) and configure `ccache` with `CCACHE_BASEDIR` and `CCACHE_NOHASHDIR=1`, while keeping `NIMCACHE` isolated per workspace (`nimcache/`). Set `CCACHE_DISABLE=1` or `POLYFORM_NO_CCACHE=1` to bypass `ccache`.
- **Content-addressed C archive cache (`just build-c-archive`):** `scripts/build_c_archive.py` hashes compiler identity, flags, headers, and C sources to build and reuse static `.a` archives across workspaces under `$POLYFORM_C_ARCHIVE_CACHE` (default `~/.cache/polyform-c-archives/nim-esphome`).
- **Doc comments:** standard Nim `## ` doc comments parsed automatically into API references.
- **Formatting authority:** `nph` is the only formatter (pinned to v0.7.0 in pre-commit, ci.yml, and Setup). Do not hand-format.
- **Pre-commit guard:** `pre-commit` in CI and on commit (`nph`, `nimble check`, YAML, file hygiene).
- **Dependencies:** Automated exclusively via Renovate (`.github/renovate.json`) with necessary-only `rangeStrategy: "update-lockfile"` and `**/*.nimble` rules for `elijahr/renovate` (GitHub native Dependabot security alerts remain enabled at the repository level).
- **The justfile is the canonical command surface:** `nimble` is an implementation detail. Add new dev workflows as `just` recipes, not as ad-hoc shell commands in README.

```bash
# Install dependencies
just setup

# Run all unit tests (bounded) or fast bundled unit tests
just test
just test-fast

# Verify embedded C++ code generation for ESP32 target
nimble check_cpp

# Lint and auto-format
just lint
just fmt

# Build documentation if modified
nimble docs
```
