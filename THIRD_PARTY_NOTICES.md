# Third-Party Notices

The project itself is licensed under the Apache License, Version 2.0 (see `LICENSE` and `NOTICE` in the repository root). The notices below are for third-party components used at runtime or embedded in templates.

This project does not vendor third-party Python packages into the repository, and embeds only minimal inline SVG icon paths in `templates/viewer_template.html`. Below are the third-party components used at runtime or embedded in templates:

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

## 3. External Runtime Runner: `uv` / `uvx`
- **Component**: `uv` / `uvx` (Astral)
- **Source**: https://github.com/astral-sh/uv
- **License**: Dual-licensed under MIT License and Apache License 2.0
- **Note**: Required only when running `analyze` without `--skip-graphify`.
