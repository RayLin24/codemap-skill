# Changelog

All notable changes to `codemap-skill` are documented in this file.

## [1.2.0] - 2026-12-26

### Added
- **Multi-framework Static Extractors (`scripts/extractors.py`)**:
  - **Python**: `include_router` / Django `include` mount-prefix resolution, Flask/FastAPI `methods=[...]`, `Annotated[T, Depends(...)]`, `AnnAssign` / `Enum` / `Literal` status extraction, Django `urlpatterns` (`path`/`re_path`), SQLAlchemy `__tablename__` / `Table(...)` / Django `Meta.db_table`, case-insensitive global API prefix constants (`API_V1_STR`/`api_prefix`/`root_path`), positional `APIRouter("/orders")` & `FastAPI(root_path=...)`, and `add_api_route` / `add_url_rule`.
  - **JS / TS / Frontend / ORM**: Express/Fastify/Hono routes (`app.use` mounts & chained `.route()`), Next.js App Router (`route.ts`) & Pages Router (`pages/api/*`) handlers, `axios.create({ baseURL })` + Nuxt `useFetch`/`$fetch` + `ky`, React Router `createBrowserRouter` / `useRoutes`, TS/Java/Kotlin enum & `as const` statuses, Prisma / Drizzle / Mongoose table extraction, and expanded external-service hints (gRPC, GraphQL, WebSocket, Email, Payment, Elasticsearch, ClickHouse, MongoDB).
  - **Go / Java / Kotlin**: Go `r.Group()` / Chi `r.Route()` / `http.HandleFunc`, multi-class Java/Kotlin parsing, JAX-RS `@Path` + `@GET`/`@POST`/`@PUT`/`@DELETE`/`@PATCH`, and Spring multi-path & multi-method arrays.
- **Callgraph & Impact Engine (`scripts/callgraph.py`)**:
  - Kotlin/Go same-directory package call preservation in ghost-edge pruning and `query_impact`, `src/main/kotlin` layer formatting, Next.js/NestJS/Svelte/Go layer role classification, `index.tsx/jsx/mjs` re-export barrels, Gradle/Rust/Django/monorepo sibling pairing, normalized URL templates (`/api/v3`, `<int:id>`, `[id]`, `[...slug]`, `/*slug`), verb-conflict guard and proxy-prefix fallback in full-stack linking, deduplicated `query_impact` with `impacted_tables`, `circular_layer` smell detection, and unmatched FE/BE route counters.
- **CLI, Doctor & Scaffold (`scripts/codemap.py`, `scripts/doctor.py`, `scripts/scaffold.py`)**:
  - Added `--version` and 5 new subcommands: `list`, `search`, `stats`, `check` (`--strict`, `--json`), and `clean` (`--graphs`, `--xfg`, `--dry-run`, `--json`; always preserves `narrative/`).
  - Added `--limit`, `--max-lines`, `--tables-only` to `trace`, impacted DB table output to `impact`, `--json` to `map`, optional `[repo]` target checks and `CODEMAP_CHROME`/`CHROME_PATH`/`CHROME_BIN`/Edge/Brave detection to `doctor`, starter Mermaid/framework stack tags to `scaffold`, and clean `SystemExit` handling for corrupt `codemap.json` / `KeyboardInterrupt`.
- **Narrative Validator (`scripts/validator.py`)**:
  - Source symbol grounding check, `tldr` minimum count, `one_liner` length warning, duplicate/tautological `glossary` detection, `state_machine.states` / Mermaid arrow checks, `sequence_mermaid` message arrow check, `tables[].ops` & non-draft `desc` checks, non-draft `TODO`/`FIXME`/`TBD` placeholder checks, expanded prose leak checks & duplicate rule/pitfall titles, plus `draft_files` & `summary_by_file` report fields.
- **Renderer (`scripts/render.py`)**:
  - Quick TOC and `render_feature_deps_mermaid()` diagram in `MODULES.md`, `is_draft`/`draft_features` badges, breadcrumb + Prev/Next navigation and clickable `depends_on`/`used_by` links in `flows/<key>.md`, coverage & unmatched-route metrics, safe `_md_code()` escaping, explicit truncation notices, trailing-newline normalization, and deterministic sorting across all outputs.
- **Offline HTML Viewer (`templates/viewer_template.html`)**:
  - Draft status indicators (precedence `stale > draft > ready > skeleton`), `"待刷新 / 待精讲"` attention quick filter, keyboard shortcuts (`/`, `?`, `[`/`]`, `Alt+Left/Right`, `1`–`5`, `Esc`), `#helpModal` shortcut & legend dialog, expand/collapse all endpoints toggle, copy deep link & offline Markdown export (`featureToMarkdown`), clickable/keyboard-accessible Overview feature-dependency SVG, enhanced state/sequence Mermaid parsing with monotonic SVG IDs, floating back-to-top button, GoLand IDE selector, and ARIA accessibility upgrades.
- **Three-Pane Interactive Map (`scripts/xfg_map.py`)**:
  - `.go`/`.svelte`/`.rs`/`.rb`/`.php` source file support, upgraded `map_role()` for NestJS/Next.js/Go/Svelte, custom `yes_label`/`no_label` on flow decisions, string pitfalls & up to 2 distinct pitfalls, `DB` participant in sequence diagrams, changed-first ordering in S2/S4 tours, git `--numstat` rename path parsing (`{old => new}` / `old => new`), API/page tags on doc cards, `origin/master`/`master` baseline detection, and clean error reporting for corrupt JSON inputs.
- **Security, Cross-Platform IDE & CI**:
  - Added `goland://` registration & `--print-desktop <scheme>` Linux XDG `.desktop` generator in `scripts/open_jetbrains.py`, ASCII control-char & scheme whitelist hardening, `OSError`-resilient `ensure_git_exclude`, configurable `CODEMAP_AST_TIMEOUT` for subprocess AST runs, expanded `tests/run_all.py` integrity checks (`manifest.json`, zero-CDN HTML, `node --check`, sample JSONs), CI version/doctor smoke checks, and `tests/round3_100_test.py`.
- **Documentation**:
  - Added `CHANGELOG.md`, `CONTRIBUTING.md`, updated `examples/toy-fullstack/README.md`, and synced `manifest.json`, `README.md`, `SKILL.md`, and `reference.md`.

## [1.1.0] - 2026-12-25

### Added
- Monorepo change detection, `validate` / `scaffold` / `doctor` commands, structured `--json` outputs across CLI commands, `templates/viewer_template.html` stale badges and print/PDF mode, Kotlin/NestJS/Go/React JSX/fetch extractors, and cross-platform JetBrains executable discovery.
- Unified zero-dependency test runner (`tests/run_all.py`), security boundary tests (`tests/security_boundaries_test.py`), and regression suites (`tests/improvements_test.py`, `tests/round2_enhancements_test.py`).

## [1.0.0] - 2026-12-24

### Added
- Initial release of `codemap` agent skill and CLI (`analyze`, `render`, `trace`, `impact`, `status`, `map`, `register-ide`).
- Local deterministic AST call-graph extraction via `uvx graphifyy[sql]==0.9.102`, Import-Scope Gated Call Filtering, full-stack frontend/backend pairing, Markdown + offline single-file HTML viewer, and vendored `xfg-coding-map` three-pane map integration.
