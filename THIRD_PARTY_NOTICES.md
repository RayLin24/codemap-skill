# Third-Party Notices

The project itself is licensed under the Apache License, Version 2.0 (see `LICENSE` and `NOTICE` in the repository root). The notices below are for third-party components used at runtime or embedded in templates.

This project does not vendor third-party Python packages. It embeds Lucide icon paths in `templates/viewer_template.html`, and vendors the xfg three-pane map engine (including its mermaid bundle) under `vendor/xfg-coding-map/`. Below are the third-party components used at runtime or embedded in templates:

## 1. Inline SVG Icons (`templates/viewer_template.html`)
- **Component**: Lucide Icons (subset of 39 inline `<svg>` path strings in `ICONS`)
- **Source**: https://lucide.dev
- **License**: ISC License
- **Note**: Standard ISC permission and copyright notice applies to the Lucide icon paths (`Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part of Feather (MIT). All other copyright (c) for Lucide are held by Lucide Contributors 2022.`).

## 2. External Runtime CLI Dependency: `graphifyy`
- **Component**: `graphifyy[sql]==0.9.102` (invoked via `uvx` during `codemap.py analyze` unless `--skip-graphify` is passed)
- **Source**: https://github.com/Graphify-Labs/graphify
- **PyPI**: https://pypi.org/project/graphifyy/0.9.102/
- **License**: Apache License 2.0 (`Apache-2.0`)
- **Note**: Not bundled or distributed inside this repository; fetched and run locally by `uvx` at execution time.

## 3. Three-pane code map engine (`vendor/xfg-coding-map/`)

- **Component**: xfg-coding-map-skills 1.1.0 (HTML engine, data spec, build / validate / render scripts, offline mermaid bundle)
- **Author**: xiaofuge
- **Source**: https://github.com/fuzhengwei/xfg-coding-map-skills
- **Commit**: `8be566f67495e5ca190b03edfea61d4c477ca6ae`
- **License**: MIT, declared in upstream `SKILL.md`. Upstream ships no `LICENSE` file; the MIT text is recorded at `vendor/xfg-coding-map/LICENSE-MIT.txt`.
- **Vendored from that commit**: `assets/code-map-template.html` (engine; its MAP-DATA region still contains the upstream xfg-2-1 sample until `build-map.mjs` replaces it), `assets/example-map.json` (upstream contract sample, not this repo's demo), `assets/vendor/mermaid.min.js`, `references/data-spec.md`, `references/scenarios.md`, `scripts/build-map.mjs`, `scripts/validate-map.js`, `scripts/render-map.mjs`, `scripts/extract-diff.sh`.
- **Local security patches** (see `vendor/xfg-coding-map/ATTRIBUTION.md`): `code-map-template.html` sets mermaid `securityLevel` to `strict`; `build-map.mjs` rejects a `--slug` that would escape `--out`; `validate-map.js` parses data literals and does not execute them. `render-map.mjs`, `extract-diff.sh`, the mermaid bundle, and the reference docs are unchanged.
- **Not vendored**: upstream `case/` (course and business maps).
- **This repo's code**: `scripts/xfg_map.py` builds the JSON contract from `codemap.json`, narrative JSON, and (for S2/S4) git diff, then calls `build-map.mjs`. The project license stays Apache-2.0.

`mermaid.min.js` is the build upstream already vendors for offline opening. Mermaid is MIT (https://github.com/mermaid-js/mermaid). The minified file has no separate license banner.

## 4. External Runtime Runner: `uv` / `uvx`
- **Component**: `uv` / `uvx` (Astral)
- **Source**: https://github.com/astral-sh/uv
- **License**: Dual-licensed under MIT License and Apache License 2.0
- **Note**: Required only when running `analyze` without `--skip-graphify`.
