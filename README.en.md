# Proteus Agent Skill (All-in-One Multi-Version Adaptive)

[简体中文](README.md) | **English**

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

An all-in-one, version-adaptive Agent Skill for Windows that lets AI coding agents (Antigravity, Claude Code, Codex, Cursor, etc.) **automatically discover and adapt to each user's installed Proteus 8.x version** before creating, editing, redrawing, and simulating real `.pdsprj` schematics.

## Key Highlights

- **All-in-One Distribution**: Bundles the skill instructions (`SKILL.md`), reference guides (`references/`), automation scripts (`scripts/`), and the pure-stdlib Python compatibility runtime (`runtime/`) in one repository—no external wheel downloads required.
- **First-Run Multi-Version Self-Adaptation**:
  - `scripts/bootstrap.py` creates `.venv-proteus`, links the bundled runtime (works offline via `.pth` fallback), and scans all installed Proteus 8.x versions and Keil/ARM toolchains.
  - `scripts/adapt_proteus.py` runs a 5-stage non-destructive probe on an **isolated Windows desktop** (never stealing focus), discovers the exact `PDS.EXE` version, UI language, native menu tree, dialog titles, and native `RELEASE/FILEVER`, then writes `proteus-profile.json` with a per-capability verification matrix.
  - If an unseen Proteus build or locale has different menu/dialog labels, `adapt_proteus.py` records full diagnostics so the Agent can adapt `proteus-profile.json` cleanly—without ever modifying Proteus DLLs or bypassing DLL fingerprint gates.
- **Single-Session Isolated Pipeline**: `scripts/finalize_pdsprj.py` combines GBK 2D annotations, disabling wire current arrows (prevents I²C `WPROBE` splits), native SDF netlist verification, native `Save As`, and optional 300-DPI 256-color VSM bitmap capture in one isolated Proteus launch.

## Quick Start for First-Time Users

1. Clone this repository into your Agent's skills folder (e.g. `~/.codex/skills/proteus-agent-skill`, `~/.claude/skills/proteus-agent-skill`, or `~/.gemini/antigravity/skills/proteus-agent-skill`).
2. Send this first-run prompt to your Agent:

```text
Use proteus-agent-skill. This is the first time running it on my PC:
1. Run scripts/bootstrap.py to set up the Python runtime and scan my Proteus and Keil installations.
2. Run scripts/adapt_proteus.py to profile my local Proteus version on an isolated desktop and generate proteus-profile.json.
3. If any menu or dialog needs adaptation, follow references/version-adaptation.md to map it and re-verify.
4. Report my Proteus version and verified capabilities, then we will build my first circuit.
```

## Attribution & License

Built on top of the MIT-licensed [Proteus_automatic_package](https://github.com/kudoumakoto6523-design/Proteus_automatic_package) and [proteus-skills](https://github.com/kudoumakoto6523-design/proteus-skills), extended with multi-version Proteus 8.x compatibility, isolated-desktop self-profiling, single-session finalization, and MCU engineering workflows.

Released under the [MIT License](LICENSE). Proteus software, device libraries, and models are not distributed with this repository.
