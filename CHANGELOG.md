# Changelog

All notable changes to `codemap-skill` are documented in this file.

## [1.3.0] - 2026-12-26

### Added
- **Polyglot, GraphQL, Async Jobs & Schema Extractors (`scripts/extractors.py`)**:
  - **Rust**: Axum (`.route`), Actix-web (`#[get/post/...]`), Rocket (`#[get/post/...]`), and Diesel `table!` / SeaORM `table_name` extraction.
  - **Ruby / Rails**: `config/routes.rb` (`resources`/`resource`/`get`/`post`/`namespace`/`scope`) and ActiveRecord (`self.table_name`, `ApplicationRecord`).
  - **PHP**: Laravel (`Route::get/post/apiResource/resource/prefix`) + Symfony `#[Route(...)]` attributes and Eloquent `$table`.
  - **C# / .NET**: ASP.NET Core `[Route]`/`[HttpGet..HttpDelete]` + Minimal API `MapGet..MapDelete` and EF Core `DbSet<T>` / `[Table]` / `ToTable`.
  - **Python Expansion**: Litestar, Django REST Framework (`@api_view`, `@action`, `router.register`), Tornado `URLSpec`, plus SQLModel, Tortoise ORM, and Peewee table extractors.
  - **GraphQL & Async Jobs**: GraphQL SDL (`.graphql`/`.gql`) + NestJS (`@Query`/`@Mutation`/`@Subscription`), Spring (`@QueryMapping`/`@MutationMapping`), Strawberry (`@strawberry.field`) resolvers; Celery (`@shared_task`/`@celery.task`), Spring (`@Scheduled`/`@KafkaListener`/`@RabbitListener`), NestJS (`@Cron`/`@Processor`), BullMQ (`new Worker`), and Go (`cron.AddFunc`/`asynq`) async jobs.
  - **Schemas & Meta-Frameworks**: Prisma `schema.prisma` (`model` + `@@map`), Alembic migrations (`op.create_table`/`alter_table`) & SQL DDL (`CREATE TABLE`), Next.js / Nuxt / SvelteKit file-based page routes, and tRPC (`trpc.<router>.<proc>.useQuery/useMutation`) frontend calls.
- **Per-Project Configuration (`scripts/config.py`)**:
  - Zero-dependency `.codemap.json`, `.codemap.toml` (stdlib `tomllib` on Python 3.11+ with built-in 3.10 fallback), and `.codemap/config.json` loader & validator with safe path containment (`resolve_safe_repo_path`) and starter generator (`generate_starter_config`).
  - Supports custom `excludes`/`extra_excludes`, `max_files`, `ast_timeout`, `default_ide`, `proxy_prefixes`, `noise_symbols`, `feature_aliases`, `menu_groups`, and explicit `frontend`/`backend`/`single` wiring.
- **Callgraph Intelligence, Coupling & Health Score (`scripts/callgraph.py`)**:
  - Multi-language source roots, layer classifiers, and same-package call preservation for Rust/Ruby/PHP/C#; Ruby/PHP/C# full-stack sibling auto-pairing; async job & GraphQL call chains integrated into `query_impact`.
  - Per-feature `coupling` metrics (`fan_in`, `fan_out`, `max_call_depth`, `endpoint_count`, `table_count`, `job_count`, `graphql_count`), deterministic architecture `health_score` (0–100 + A–F grade + breakdown), `deep_call_chain` & `god_feature` smells, and capped `unmatched_fe_calls` / `unmatched_be_apis` lists.
- **Snapshot Diffing & Multi-Format Exporters (`scripts/export.py`)**:
  - Snapshot comparison (`compute_codemap_diff`, `format_diff_report`) with automatic `codemap.prev.json` archival during `analyze`.
  - Exporters for OpenAPI 3.0.3 (`openapi`), Graphviz DOT (`dot`), standalone Mermaid (`mermaid`), RFC 4180 CSV (`csv`), SARIF 2.1.0 (`sarif`), single-file Markdown bundle (`bundle` / `CODEMAP_BUNDLE.md`), and source-grounded AI subagent prompt packets (`build_prompt_packets`).
- **Expanded CLI & Diagnostics (`scripts/codemap.py`, `scripts/doctor.py`)**:
  - Added 7 new subcommands: `init`, `diff`, `export`, `prompt`, `tables`, `endpoints`, and hardened local static server `serve` (with `--check` and strict path/symlink traversal rejection returning HTTP 403).
  - Added `--config` on `analyze`/`render`/`doctor`, `--bundle` on `render`, `--list`/`--schemes`/`--json` on `register-ide`, plus upgraded `stats`/`status`/`impact`/`search`/`clean`/`doctor` (`tomllib`, `encoding`, `repo.config`, `repo.prev_snapshot`, `repo.xfg_maps`).
- **Validator, Scaffolder & Renderer (`scripts/validator.py`, `scripts/scaffold.py`, `scripts/render.py`)**:
  - Validator: `key_steps[].layer`, `flow[].actor`/`kind`, balanced `sequence_mermaid` & `state_machine.mermaid` blocks, static DB table cross-check, long sentence (>100 chars) warnings, and 0–100 `quality_score`.
  - Scaffolder: expanded polyglot tech-stack detection, `be_jobs` & `be_graphql` grounding, and starter `rules`/`glossary` hints.
  - Renderer: Health Score & Grade header, Coupling & Call Depth table, Async Jobs & GraphQL sections, Layer Dependency & Module-Table Mermaid graphs, unmatched route audit in `MODULES.skeleton.md`, and `CODEMAP_BUNDLE.md` generation.
- **Offline HTML Viewer (`templates/viewer_template.html`)**:
  - Circular SVG Health Score gauge & snapshot Diff Summary banner on Overview, interactive Layer Dependency SVG, `Ctrl+K` / `Cmd+K` Command Palette, Favorites/Pinning (`localStorage` + `"已收藏"` filter), interactive SVG Zoom/Reset/Download controls, Unmatched FE/BE route audit sub-tabs, Async Jobs & GraphQL cards, Overview Markdown export, compact reading density toggle, XSS-safe `<mark class="hl">` search highlighting, and 8 JetBrains IDEs (`rider`, `rustrover`, `phpstorm`, `rubymine` added + `DATA.default_ide`).
- **Three-Pane Map, IDE Handlers, Integrity & Tests (`scripts/xfg_map.py`, `scripts/open_jetbrains.py`, `tests/round4_100_test.py`)**:
  - `xfg_map`: C#/Rust/Ruby/PHP/GraphQL role mapping, `be_jobs` & `be_graphql` tree & doc-card badges, deterministic `build_overview` ordering, and `CODEMAP_XFG_TIMEOUT`.
  - `open_jetbrains`: 8 JetBrains schemes (`pycharm`, `webstorm`, `idea`, `goland`, `rider`, `rustrover`, `phpstorm`, `rubymine`) with `--list-schemes` and `--check <scheme>`.
  - Strengthened `tests/run_all.py` semver/module/UI-anchor integrity checks, updated CI smoke checks, and added comprehensive `tests/round4_100_test.py`.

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
