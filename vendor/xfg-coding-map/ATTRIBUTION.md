# Attribution

The files in this directory (except this ATTRIBUTION.md) are taken from
[fuzhengwei/xfg-coding-map-skills](https://github.com/fuzhengwei/xfg-coding-map-skills)
at commit `8be566f67495e5ca190b03edfea61d4c477ca6ae`.

- Author: xiaofuge
- Version declared in upstream `SKILL.md`: 1.1.0
- License declared in upstream `SKILL.md`: MIT
- Upstream has no separate `LICENSE` file. This repository stays Apache-2.0.
  The MIT grant is recorded in the root `NOTICE`.

What is included, unchanged, so generation stays "replace the MAP-DATA region":

- `assets/code-map-template.html` — rendering engine. The MAP-DATA region ships
  with upstream's xfg-2-1 sample. `build-map.mjs` replaces that region.
- `assets/example-map.json` — upstream JSON contract sample (the same xfg-2-1
  chapter). It is not this repo's demo. This repo generates maps from
  `examples/toy-fullstack`.
- `assets/vendor/mermaid.min.js` — mermaid bundled by upstream for offline open.
- `references/data-spec.md`, `references/scenarios.md`
- `scripts/build-map.mjs`, `scripts/validate-map.js`, `scripts/render-map.mjs`,
  `scripts/extract-diff.sh`

Not included: upstream `case/` (course and business maps). Those pages are not
relicensed into this repository.

This repository's generator is `scripts/xfg_map.py`. It writes a JSON contract
and calls `build-map.mjs`. It does not edit the engine.
