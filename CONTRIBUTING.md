# Contributing to codemap-skill

Thanks for contributing to `codemap-skill`! Keep the following core design principles in mind when proposing changes.

## Core Constraints

1. **Python 3.10+ Standard Library Only**
   - Everything under `scripts/` and `tests/` must run with zero `pip install` dependencies.
   - Only external CLI tools invoked optionally via subprocess are `uvx` (for `graphifyy[sql]==0.9.102`), `git`, and `node` (for vendored `xfg-coding-map`).
2. **Offline, Zero-CDN HTML Artifacts**
   - `templates/viewer_template.html` must never reference external `http://` or `https://` scripts, fonts, or stylesheets.
   - All interactive features (search, SVG diagrams, Markdown export, print layout, shortcuts) must work when opened offline via `file://`.
3. **Zero Git Pollution**
   - Generated `.codemap/` artifacts belong in `.git/info/exclude` (never mutate a target repository's tracked `.gitignore`).
4. **Security Boundaries**
   - Never relax path-traversal containment, HTML/XSS escaping, Git ref validation (`--baseline` / `--current`), or IDE URI path hardening in `scripts/open_jetbrains.py`.
   - Never alter vendored engine security guarantees under `vendor/xfg-coding-map/`.

## Local Verification

Run the unified test suite before opening a PR:

```bash
# Fast checks: manifest/SKILL/viewer JS integrity + all unittest suites (no uvx needed)
python3 tests/run_all.py --fast --verbose

# Full suite: includes end-to-end smoke_test.py (uvx) and xfg_map_test.py (uvx + node)
python3 tests/run_all.py --verbose
```

If you have `ruff` and `mypy` installed locally:

```bash
ruff check --select F,E,B,W --ignore E501 scripts/ tests/
mypy --ignore-missing-imports scripts/
```

## Adding New Extractors or CLI Commands

- **Extractors (`scripts/extractors.py`)**: Keep regex and AST parsers resilient to malformed or partial source files (never raise unhandled syntax errors on third-party repos). Add unit tests covering positive, edge-case, and negative inputs.
- **CLI Subcommands (`scripts/codemap.py`)**: Support `--json` output for automation wherever practical, read `codemap.json` through `_load_codemap_json()`, and document new subcommands/flags in `README.md`, `reference.md`, and `SKILL.md`.
- **Manifest Integrity**: Whenever adding a new file under `scripts/`, register it in `manifest.json["files"]` (`tests/run_all.py` enforces this automatically).
- **Viewer Changes (`templates/viewer_template.html`)**: Verify JavaScript syntax (`tests/run_all.py` runs `node --check` automatically when Node is available) and preserve the `__PAGE_TITLE__` and `__CODEMAP_JSON__` replacement slots.
