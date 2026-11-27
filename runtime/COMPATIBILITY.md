# Multi-Version Proteus 8.x Compatibility Notes

This runtime (`runtime/api/`) extends `proteus-automatic-api` with portable resource discovery and profile-driven UI adaptation (`proteus_compat.py`).

## Verified Baselines

| Proteus Build | Offline Create/Edit | Real `.LIB` Import | Native SDF & `Save As` | Isolated VSM Run & 300-DPI Export | 8.16 DLL-Coupled `run_for` / Memory Controls |
|---|---|---|---|---|---|
| **8.16 SP3 (8.16.36097)** | Verified | Verified | Verified | Verified | Verified (matching DLL SHA-256) |
| **8.17 SP2 CN (8.17.37159)** | Verified (two-string CDB header & legacy PIN row fixes) | Verified (`package=` override, `$` pin text fix, DHT11 ASCII fix) | Verified (`WM_INITMENUPOPUP` menu refresh, CN/EN dialogs, `GT` SDF terminal) | Verified (isolated `WinSta0` desktop) | Unsupported (DLL fingerprints differ; fail-closed) |
| **Other 8.x (8.9 / 8.13 / 8.15 / EN / CN / Other)** | Auto-probed by `scripts/adapt_proteus.py` | Auto-probed | Auto-probed & profile-mapped | Auto-probed | Unsupported unless DLL hashes match |

## Key Compatibility Fixes Included

1. **`component_codec.py`**:
   - Explicit `library_directory`, `seed_project`, and `package=` override (e.g. `STM32F103C8` LQFP48 `QFP50P900X900X160-48`).
   - Handles `$`-prefixed pin text (such as SSD1306 `$RES`/`$CS`/`D/$C`) without mistaking them for missing graphic symbols.
   - Supports legacy 8051 `IP/OP/IO/PP` pinout lines, `{NC=...}` pads, `ELEMENTS=1`, `GATESWAP=FALSE`, and unbraced `PIN` rows in newer STM32 libraries.
   - Normalizes non-ASCII degree sign (`°C` -> `C`) in `DHT11` default properties so ASCII encoding succeeds cleanly.
2. **`proteus_project.py`**:
   - Parses both length-prefixed header strings in CDB v7 root sheets (handling 8.17's `'Master Sheet'` second field cleanly).
3. **`proteus_session.py` & `measurements.py`**:
   - Accepts `GT` supply endpoints in flattened SDF netlists.
   - Supports `visible=True`, dismisses both English (`Reports Uploading`) and Chinese (`上传报告`) crash-upload dialogs, and recognizes localized Graph menu labels.
4. **`proteus_compat.py`**:
   - Scans Registry + common directories + `ProgramData` for all installed Proteus versions, reading real PE versions from `PDS.EXE`.
   - Loads `proteus-profile.json` dynamically so `AdaptiveSession`, `AdaptiveSimulation`, and `IsolatedDesktop` work across versions and UI languages without modifying Proteus binaries.
