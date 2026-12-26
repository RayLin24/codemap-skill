"""Comprehensive regression tests for Round 4 (v1.3.0 — 100 improvements).

Zero external dependencies: exercises all 10 workstreams using Python 3.10+ stdlib only.
"""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import callgraph  # noqa: E402
import codemap as codemap_cli  # noqa: E402
import config as codemap_config  # noqa: E402
import doctor  # noqa: E402
import export as codemap_export  # noqa: E402
import extractors  # noqa: E402
import open_jetbrains  # noqa: E402
import render  # noqa: E402
import scaffold  # noqa: E402
import validator  # noqa: E402
import xfg_map  # noqa: E402


def _write_files(root: Path, mapping: dict[str, str]) -> list[str]:
    files: list[str] = []
    for rel, content in mapping.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        files.append(rel)
    return files


def _write_graph(graph_dir: Path, nodes: list[dict], links: list[dict]) -> None:
    graph_dir.mkdir(parents=True, exist_ok=True)
    (graph_dir / "graph.json").write_text(
        json.dumps({"nodes": nodes, "links": links}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _all_entries(meta: dict, kind: str) -> list[dict]:
    out: list[dict] = []
    for f, items in (meta.get("entries") or {}).items():
        for it in items:
            if it.get("kind") == kind:
                rec = dict(it)
                rec.setdefault("file", f)
                out.append(rec)
    return out


def _run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "codemap.py"), *args],
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


class Round4ExtractorsTest(unittest.TestCase):
    """#1-#10: Polyglot backend/frontend/schema/GraphQL/async-job extractors."""

    def test_rust_axum_actix_rocket_and_diesel_seaorm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            files = _write_files(
                repo,
                {
                    "Cargo.toml": '[package]\nname = "demo-rs"\n',
                    "src/routes/orders.rs": (
                        'use axum::{Router, routing::{get, post}};\n'
                        'pub fn routes() -> Router {\n'
                        '    Router::new()\n'
                        '        .route("/api/orders", get(list_orders).post(create_order))\n'
                        '}\n'
                        '#[get("/api/orders/{id}")]\n'
                        'pub async fn get_order() {}\n'
                        '#[post("/api/orders/cancel", data = "<req>")]\n'
                        'pub async fn cancel_order() {}\n'
                    ),
                    "src/models/schema.rs": (
                        'diesel::table! {\n'
                        '    order_items (id) {\n'
                        '        id -> Int4,\n'
                        '    }\n'
                        '}\n'
                        '#[sea_orm(table_name = "order_invoices")]\n'
                        'pub struct Model {}\n'
                    ),
                },
            )
            meta = extractors.extract_repo_metadata(repo, files, callgraph.detect_roots(files))
            eps = {(e["method"], e["path"]) for e in _all_entries(meta, "api")}
            self.assertIn(("GET", "/api/orders"), eps)
            self.assertIn(("POST", "/api/orders"), eps)
            self.assertIn(("GET", "/api/orders/{id}"), eps)
            self.assertIn(("POST", "/api/orders/cancel"), eps)
            self.assertIn("order_items", meta["file_tables"].get("src/models/schema.rs", {}))
            self.assertIn("order_invoices", meta["file_tables"].get("src/models/schema.rs", {}))

    def test_ruby_rails_routes_and_activerecord(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            files = _write_files(
                repo,
                {
                    "Gemfile": 'gem "rails"\n',
                    "config/routes.rb": (
                        'Rails.application.routes.draw do\n'
                        '  namespace :api do\n'
                        '    resources :invoices, only: [:index, :create]\n'
                        '    get "/health", to: "health#show"\n'
                        '  end\n'
                        'end\n'
                    ),
                    "app/models/invoice.rb": (
                        'class Invoice < ApplicationRecord\n'
                        '  self.table_name = "billing_invoices"\n'
                        'end\n'
                    ),
                },
            )
            meta = extractors.extract_repo_metadata(repo, files, callgraph.detect_roots(files))
            eps = {(e["method"], e.get("full_path") or e["path"]) for e in _all_entries(meta, "api")}
            self.assertIn(("ANY", "/api/invoices"), eps)
            self.assertIn(("GET", "/api/health"), eps)
            self.assertIn("billing_invoices", meta["file_tables"].get("app/models/invoice.rb", {}))

    def test_php_laravel_symfony_and_eloquent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            files = _write_files(
                repo,
                {
                    "composer.json": '{"require": {"laravel/framework": "^11.0"}}\n',
                    "routes/api.php": (
                        "<?php\n"
                        "Route::prefix('v1')->group(function () {\n"
                        "    Route::get('/tickets', [TicketController::class, 'index']);\n"
                        "    Route::apiResource('comments', CommentController::class);\n"
                        "});\n"
                    ),
                    "app/Http/Controllers/ReportController.php": (
                        "<?php\n"
                        "class ReportController {\n"
                        "    #[Route('/api/reports', methods: ['GET', 'POST'])]\n"
                        "    public function handleReports() {}\n"
                        "}\n"
                    ),
                    "app/Models/Ticket.php": (
                        "<?php\n"
                        "class Ticket extends Model {\n"
                        "    protected $table = 'support_tickets';\n"
                        "}\n"
                    ),
                },
            )
            meta = extractors.extract_repo_metadata(repo, files, callgraph.detect_roots(files))
            eps = {(e["method"], e.get("full_path") or e["path"]) for e in _all_entries(meta, "api")}
            self.assertIn(("GET", "/v1/tickets"), eps)
            self.assertIn(("ANY", "/v1/comments"), eps)
            self.assertIn(("GET", "/api/reports"), eps)
            self.assertIn(("POST", "/api/reports"), eps)
            self.assertIn("support_tickets", meta["file_tables"].get("app/Models/Ticket.php", {}))

    def test_csharp_aspnet_minimal_api_and_efcore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            files = _write_files(
                repo,
                {
                    "Demo.csproj": "<Project></Project>\n",
                    "Controllers/ProductsController.cs": (
                        '[ApiController]\n'
                        '[Route("api/[controller]")]\n'
                        'public class ProductsController : ControllerBase {\n'
                        '    [HttpGet("{id}")]\n'
                        '    public IActionResult GetById(int id) => Ok();\n'
                        '    [HttpPost]\n'
                        '    public IActionResult Create() => Ok();\n'
                        '}\n'
                    ),
                    "Program.cs": (
                        'app.MapGet("/api/ping", () => "pong");\n'
                        'app.MapDelete("/api/cache/{key}", ClearCache);\n'
                    ),
                    "Data/AppDbContext.cs": (
                        '[Table("catalog_products")]\n'
                        'public class Product {}\n'
                        'public class AppDbContext : DbContext {\n'
                        '    public DbSet<Product> Products { get; set; }\n'
                        '    protected override void OnModelCreating(ModelBuilder b) {\n'
                        '        b.Entity<Order>().ToTable("sales_orders");\n'
                        '    }\n'
                        '}\n'
                    ),
                },
            )
            meta = extractors.extract_repo_metadata(repo, files, callgraph.detect_roots(files))
            eps = {(e["method"], e.get("full_path") or e["path"]) for e in _all_entries(meta, "api")}
            self.assertIn(("GET", "/api/products/{id}"), eps)
            self.assertIn(("POST", "/api/products"), eps)
            self.assertIn(("GET", "/api/ping"), eps)
            self.assertIn(("DELETE", "/api/cache/{key}"), eps)
            tbls = meta["file_tables"].get("Data/AppDbContext.cs", {})
            self.assertIn("catalog_products", tbls)
            self.assertIn("sales_orders", tbls)

    def test_python_litestar_drf_tornado_and_orms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            files = _write_files(
                repo,
                {
                    "app/litestar_routes.py": (
                        'from litestar import get, post\n'
                        '@get("/api/metrics")\n'
                        'async def get_metrics() -> dict:\n'
                        '    return {}\n'
                        '@post("/api/metrics/reset")\n'
                        'async def reset_metrics() -> None:\n'
                        '    pass\n'
                    ),
                    "app/drf_views.py": (
                        '@api_view(["GET", "POST"])\n'
                        'def task_list(request):\n'
                        '    pass\n'
                        'class TaskViewSet:\n'
                        '    @action(detail=True, methods=["post"], url_path="archive")\n'
                        '    def archive_task(self, request):\n'
                        '        pass\n'
                        'router.register(r"tasks", TaskViewSet)\n'
                    ),
                    "app/tornado_app.py": (
                        'handlers = [\n'
                        '    URLSpec(r"/ws/events", EventsHandler),\n'
                        ']\n'
                    ),
                    "app/models.py": (
                        'class Ledger(SQLModel, table=True):\n'
                        '    __tablename__ = "ledger_entries"\n'
                        'class AuditLog(TortoiseModel):\n'
                        '    class Meta:\n'
                        '        table = "audit_logs"\n'
                        'class SessionRec(PeeweeModel):\n'
                        '    class Meta:\n'
                        '        table_name = "user_sessions"\n'
                    ),
                },
            )
            meta = extractors.extract_repo_metadata(repo, files, callgraph.detect_roots(files))
            eps = {(e["method"], e["path"]) for e in _all_entries(meta, "api")}
            self.assertIn(("GET", "/api/metrics"), eps)
            self.assertIn(("POST", "/api/metrics/reset"), eps)
            self.assertTrue(any(p.endswith("/archive") for _m, p in eps))
            self.assertTrue(any("tasks" in p for _m, p in eps))
            self.assertTrue(any("/ws/events" in p for _m, p in eps))
            tbls = meta["file_tables"].get("app/models.py", {})
            self.assertIn("ledger_entries", tbls)
            self.assertIn("audit_logs", tbls)
            self.assertIn("user_sessions", tbls)

    def test_graphql_async_jobs_prisma_alembic_ddl_and_meta_frameworks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            files = _write_files(
                repo,
                {
                    "schema/api.graphql": (
                        "type Query {\n"
                        "  orderById(id: ID!): Order\n"
                        "}\n"
                        "type Mutation {\n"
                        "  approveOrder(id: ID!): Boolean\n"
                        "}\n"
                    ),
                    "src/resolvers/order.resolver.ts": (
                        "export class OrderResolver {\n"
                        "  @Query(() => Order)\n"
                        "  findOrder() {}\n"
                        "  @Mutation(() => Boolean)\n"
                        "  cancelOrder() {}\n"
                        "  @Cron('0 * * * *')\n"
                        "  reconcileOrders() {}\n"
                        "}\n"
                    ),
                    "src/workers/mail.worker.ts": (
                        "const worker = new Worker('email-dispatch', async (job) => {});\n"
                    ),
                    "app/tasks.py": (
                        "@shared_task(name='billing.sync_invoices')\n"
                        "def sync_invoices():\n"
                        "    pass\n"
                    ),
                    "src/jobs/SyncJob.java": (
                        "class SyncJob {\n"
                        "  @Scheduled(cron = \"0 0 * * * *\")\n"
                        "  public void nightlySync() {}\n"
                        "  @KafkaListener(topics = \"orders.created\")\n"
                        "  public void onOrderCreated() {}\n"
                        "}\n"
                    ),
                    "internal/jobs/scheduler.go": (
                        'func Register() {\n'
                        '  c.AddFunc("0 * * * *", runCleanup)\n'
                        '  mux.HandleFunc("email:deliver", handleEmail)\n'
                        '}\n'
                    ),
                    "prisma/schema.prisma": (
                        'model InvoiceRecord {\n'
                        '  id Int @id\n'
                        '  @@map("prisma_invoices")\n'
                        '}\n'
                    ),
                    "alembic/versions/001_init.py": (
                        'def upgrade():\n'
                        '    op.create_table("alembic_wallets", sa.Column("id", sa.Integer))\n'
                    ),
                    "migrations/002_ddl.sql": (
                        'CREATE TABLE IF NOT EXISTS ddl_payments (id INT PRIMARY KEY);\n'
                    ),
                    "app/orders/[id]/page.tsx": (
                        'export default function OrderDetailPage() {\n'
                        '  const mut = trpc.order.approve.useMutation();\n'
                        '  return null;\n'
                        '}\n'
                    ),
                    "pages/billing/index.vue": "<template><div/></template>\n",
                    "src/routes/settings/+page.svelte": "<main/>\n",
                },
            )
            meta = extractors.extract_repo_metadata(repo, files, callgraph.detect_roots(files))

            gql_ops = {(g["method"], g["path"]) for g in _all_entries(meta, "graphql")}
            self.assertIn(("QUERY", "graphql:orderById"), gql_ops)
            self.assertIn(("MUTATION", "graphql:approveOrder"), gql_ops)
            self.assertIn(("QUERY", "graphql:findOrder"), gql_ops)
            self.assertIn(("MUTATION", "graphql:cancelOrder"), gql_ops)

            jobs = _all_entries(meta, "job")
            job_handlers = {j["handler"] for j in jobs}
            self.assertIn("sync_invoices", job_handlers)
            self.assertIn("reconcileOrders", job_handlers)
            self.assertIn("nightlySync", job_handlers)
            self.assertIn("onOrderCreated", job_handlers)
            self.assertTrue(any("email-dispatch" in (j.get("path", "") + j.get("handler", "")) for j in jobs))
            self.assertTrue(any(j["file"].endswith("scheduler.go") for j in jobs))

            self.assertIn("prisma_invoices", meta["file_tables"].get("prisma/schema.prisma", {}))
            self.assertIn("alembic_wallets", meta["file_tables"].get("alembic/versions/001_init.py", {}))
            self.assertIn("ddl_payments", meta["file_tables"].get("migrations/002_ddl.sql", {}))

            fe_paths = {p["path"] for p in _all_entries(meta, "page")}
            self.assertIn("/orders/:id", fe_paths)
            self.assertIn("/billing", fe_paths)
            self.assertIn("/settings", fe_paths)

            trpc_calls = [c for c in _all_entries(meta, "call") if "/trpc/" in (c.get("path") or "")]
            self.assertTrue(any("order.approve" in c["path"] and c["method"] == "POST" for c in trpc_calls))


class Round4ConfigAndCallgraphTest(unittest.TestCase):
    """#11-#30: Project config loader/validator & callgraph intelligence/metrics."""

    def test_config_json_toml_fallback_validation_and_safe_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "my-api"
            fe = root / "my-web"
            repo.mkdir()
            fe.mkdir()

            # Direct TOML fallback parser test (Python 3.10 path)
            toml_text = (
                '# comment\n'
                'single = false\n'
                'max_files = 1234\n'
                'default_ide = "rustrover"\n'
                'extra_excludes = ["gen", "tmp"]\n'
                'proxy_prefixes = ["/gateway"]\n'
                '[feature_aliases]\n'
                'leave_v2 = "leave"\n'
                '[menu_groups]\n'
                'leave = "HR"\n'
            )
            parsed = codemap_config._parse_toml_fallback(toml_text)
            self.assertEqual(parsed["max_files"], 1234)
            self.assertEqual(parsed["default_ide"], "rustrover")
            self.assertEqual(parsed["extra_excludes"], ["gen", "tmp"])
            self.assertEqual(parsed["feature_aliases"]["leave_v2"], "leave")
            self.assertEqual(parsed["menu_groups"]["leave"], "HR")

            # Load .codemap.toml via load_project_config
            (repo / ".codemap.toml").write_text(toml_text, encoding="utf-8")
            loaded = codemap_config.load_project_config(repo)
            self.assertTrue(loaded["found"])
            self.assertEqual(loaded["errors"], [])
            self.assertEqual(loaded["default_ide"], "rustrover")
            self.assertEqual(loaded["extra_excludes"], ["gen", "tmp"])
            self.assertEqual(loaded["feature_aliases"]["leave_v2"], "leave")

            # Validation errors & warnings
            errs, warns = codemap_config.validate_config(
                {
                    "default_ide": "not-an-ide",
                    "max_files": -5,
                    "feature_aliases": ["bad"],
                    "unknown_key": 1,
                },
                repo=repo,
            )
            self.assertTrue(any("default_ide" in w for w in warns))
            self.assertTrue(any("max_files" in e for e in errs))
            self.assertTrue(any("feature_aliases" in e for e in errs))
            self.assertTrue(any("unknown_key" in w for w in warns))

            # Safe repo path containment: sibling allowed, deep escape blocked, control chars blocked
            ok_path, ok_err = codemap_config.resolve_safe_repo_path(repo, "../my-web")
            self.assertIsNone(ok_err)
            self.assertEqual(ok_path, fe.resolve())

            bad_path, bad_err = codemap_config.resolve_safe_repo_path(repo, "../../../../etc/passwd")
            self.assertIsNone(bad_path)
            self.assertIsNotNone(bad_err)

            ctrl_path, ctrl_err = codemap_config.resolve_safe_repo_path(repo, "bad\x00path")
            self.assertIsNone(ctrl_path)
            self.assertIsNotNone(ctrl_err)

            # Starter config generator
            starter = codemap_config.generate_starter_config(repo, frontend=fe, backend=repo)
            self.assertEqual(starter["frontend"], "../my-web")
            self.assertEqual(starter["backend"], ".")
            self.assertEqual(starter["default_ide"], "auto")

    def test_callgraph_polyglot_coupling_health_smells_and_jobs_impact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Sibling pair detection for Ruby/PHP/C#
            cs_api = root / "shop-api"
            cs_web = root / "shop-web"
            cs_api.mkdir()
            cs_web.mkdir()
            (cs_api / "Shop.csproj").write_text("<Project/>", encoding="utf-8")
            (cs_web / "package.json").write_text('{"dependencies":{"react":"^18"}}', encoding="utf-8")
            det_fe, det_be = callgraph.detect_sibling_pair(cs_api)
            self.assertEqual(det_fe, cs_web.resolve())
            self.assertEqual(det_be, cs_api.resolve())

            # Same-package preservation for C#, Rust, PHP
            self.assertTrue(callgraph._is_same_package_call("src/Orders/A.cs", "src/Orders/B.cs"))
            self.assertTrue(callgraph._is_same_package_call("src/orders/a.rs", "src/orders/b.rs"))
            self.assertTrue(callgraph._is_same_package_call("app/Http/A.php", "app/Http/B.php"))
            self.assertFalse(callgraph._is_same_package_call("src/Orders/A.cs", "src/Billing/B.cs"))

            # Full analyze_single_repo + link_fullstack_repos with jobs, GraphQL, custom config, deep chain
            be = root / "demo-api"
            fe = root / "demo-web"
            be_files = _write_files(
                be,
                {
                    "pyproject.toml": '[project]\nname="demo-api"\n',
                    "app/api/orders.py": (
                        'from fastapi import APIRouter\n'
                        'from app.services.order_svc import s1\n'
                        'router = APIRouter(prefix="/orders")\n'
                        '@router.post("/create")\n'
                        'def create_order():\n'
                        '    return s1()\n'
                        '@router.get("/orphan")\n'
                        'def orphan_be():\n'
                        '    return {}\n'
                    ),
                    "app/services/order_svc.py": (
                        'def s1(): return s2()\n'
                        'def s2(): return s3()\n'
                        'def s3(): return s4()\n'
                        'def s4(): return s5()\n'
                        'def s5(): return s6()\n'
                        'def s6():\n'
                        '    # SELECT * FROM order_records\n'
                        '    return True\n'
                    ),
                    "app/tasks/order_jobs.py": (
                        '@shared_task\n'
                        'def sync_orders():\n'
                        '    return s6()\n'
                    ),
                    "app/graphql/orders.graphql": (
                        'type Query {\n'
                        '  orderSummary: String\n'
                        '}\n'
                    ),
                },
            )
            fe_files = _write_files(
                fe,
                {
                    "package.json": '{"dependencies":{"vue":"^3"}}\n',
                    "src/api/orders.ts": (
                        'export const createOrder = () => axios.post("/gw/orders/create");\n'
                        'export const ghostCall = () => axios.get("/gw/ghost/missing");\n'
                    ),
                    "src/views/OrdersPage.vue": "<template><div/></template>\n",
                },
            )

            be_gdir = root / "out" / "graphs" / "be"
            _write_graph(
                be_gdir,
                [
                    {"id": "f_api", "label": "orders.py", "source_file": "app/api/orders.py", "file_type": "code"},
                    {"id": "fn_create", "label": "create_order()", "source_file": "app/api/orders.py", "line": 5},
                    {"id": "fn_orphan", "label": "orphan_be()", "source_file": "app/api/orders.py", "line": 8},
                    {"id": "f_svc", "label": "order_svc.py", "source_file": "app/services/order_svc.py", "file_type": "code"},
                    {"id": "fn_s1", "label": "s1()", "source_file": "app/services/order_svc.py", "line": 1},
                    {"id": "fn_s2", "label": "s2()", "source_file": "app/services/order_svc.py", "line": 2},
                    {"id": "fn_s3", "label": "s3()", "source_file": "app/services/order_svc.py", "line": 3},
                    {"id": "fn_s4", "label": "s4()", "source_file": "app/services/order_svc.py", "line": 4},
                    {"id": "fn_s5", "label": "s5()", "source_file": "app/services/order_svc.py", "line": 5},
                    {"id": "fn_s6", "label": "s6()", "source_file": "app/services/order_svc.py", "line": 6},
                    {"id": "f_job", "label": "order_jobs.py", "source_file": "app/tasks/order_jobs.py", "file_type": "code"},
                    {"id": "fn_job", "label": "sync_orders()", "source_file": "app/tasks/order_jobs.py", "line": 2},
                    {"id": "f_gql", "label": "orders.graphql", "source_file": "app/graphql/orders.graphql", "file_type": "code"},
                ],
                [
                    {"source": "f_api", "target": "f_svc", "relation": "imports_from"},
                    {"source": "f_job", "target": "f_svc", "relation": "imports_from"},
                    {"source": "fn_create", "target": "fn_s1", "relation": "calls"},
                    {"source": "fn_s1", "target": "fn_s2", "relation": "calls"},
                    {"source": "fn_s2", "target": "fn_s3", "relation": "calls"},
                    {"source": "fn_s3", "target": "fn_s4", "relation": "calls"},
                    {"source": "fn_s4", "target": "fn_s5", "relation": "calls"},
                    {"source": "fn_s5", "target": "fn_s6", "relation": "calls"},
                    {"source": "fn_job", "target": "fn_s6", "relation": "calls"},
                ],
            )
            fe_gdir = root / "out" / "graphs" / "fe"
            _write_graph(
                fe_gdir,
                [
                    {"id": "fe_api", "label": "orders.ts", "source_file": "src/api/orders.ts", "file_type": "code"},
                    {"id": "fe_create", "label": "createOrder()", "source_file": "src/api/orders.ts", "line": 1},
                    {"id": "fe_page", "label": "OrdersPage.vue", "source_file": "src/views/OrdersPage.vue", "file_type": "code"},
                ],
                [{"source": "fe_page", "target": "fe_api", "relation": "imports_from"}],
            )
            _ = (be_files, fe_files)

            cfg = {
                "noise_symbols": ["custom_noop"],
                "feature_aliases": {"order_jobs": "orders"},
                "menu_groups": {"orders": "Commerce"},
                "proxy_prefixes": ["/gw"],
            }
            be_data = callgraph.analyze_single_repo(
                be,
                be_gdir,
                excludes=[],
                repo_role="backend",
                project_config=cfg,
            )
            fe_data = callgraph.analyze_single_repo(fe, fe_gdir, excludes=[], repo_role="frontend")
            fs_data = callgraph.link_fullstack_repos(fe_data, be_data, project_config=cfg)

            # Custom proxy_prefixes matched POST /gw/orders/create -> /orders/create
            orders_feat = fs_data["unified_features"]["orders"]
            self.assertEqual(len(orders_feat["fullstack_links"]), 1)
            self.assertEqual(orders_feat["fullstack_links"][0]["be_path"], "/orders/create")
            self.assertIn("Commerce", orders_feat["menu_groups"])
            self.assertTrue(len(orders_feat["be_jobs"]) >= 1)
            self.assertTrue(len(orders_feat["be_graphql"]) >= 1)

            # Coupling & health score & deep_call_chain smell
            self.assertIn("coupling", orders_feat)
            self.assertGreaterEqual(orders_feat["coupling"]["max_call_depth"], 6)
            self.assertIn("health_score", fs_data)
            self.assertGreaterEqual(fs_data["health_score"]["score"], 0)
            self.assertLessEqual(fs_data["health_score"]["score"], 100)
            self.assertIn(fs_data["health_score"]["grade"], {"A", "B", "C", "D", "F"})
            be_smell_kinds = {s["kind"] for s in be_data["smells"]}
            self.assertIn("deep_call_chain", be_smell_kinds)

            # Unmatched FE & BE lists populated
            self.assertTrue(any("/gw/ghost/missing" in x["url"] for x in fs_data["unmatched_fe_calls"]))
            self.assertTrue(any("/orders/orphan" in x["path"] for x in fs_data["unmatched_be_apis"]))

            # query_impact traces up to impacted_apis AND impacted_jobs
            imp = callgraph.query_impact(be_gdir, "s6", fs_data, depth=8)
            self.assertTrue(any(a["path"] == "/orders/create" for a in imp["impacted_apis"]))
            self.assertTrue(any(j["handler"] == "sync_orders" for j in imp["impacted_jobs"]))


class Round4ExportCliSecurityTest(unittest.TestCase):
    """#31-#50, #87, #90: Diff, exporters, CLI subcommands, doctor, serve containment."""

    def _make_sample_codemap(self, repo: Path) -> dict:
        return {
            "mode": "fullstack",
            "generated_at": "2026-12-26T00:00:00Z",
            "default_ide": "rustrover",
            "health_score": {"score": 88, "grade": "B", "breakdown": {"base": 100, "smell_penalty": 4, "route_match_penalty": 8}},
            "frontend": {
                "repo": str(repo),
                "repo_name": "demo-web",
                "git": {"branch": "main", "commit": "1111111"},
                "graph_dir": str(repo / ".codemap" / "graphs" / "fe"),
                "totals": {"code_files": 4, "pruned_ghost_edges": 1},
                "layers": {"src/views": {"role": "frontend", "file_count": 2, "symbol_count": 6, "depends_on": {"src/api": 1}}},
                "smells": [],
                "features": {},
            },
            "backend": {
                "repo": str(repo),
                "repo_name": "demo-api",
                "git": {"branch": "main", "commit": "2222222"},
                "graph_dir": str(repo / ".codemap" / "graphs" / "be"),
                "totals": {"code_files": 6, "pruned_ghost_edges": 3},
                "layers": {
                    "app/api": {"role": "api", "file_count": 2, "symbol_count": 8, "depends_on": {"app/services": 2}},
                    "app/services": {"role": "service", "file_count": 2, "symbol_count": 10, "depends_on": {"app/repo": 1}},
                },
                "smells": [{"kind": "deep_call_chain", "severity": "info", "feature": "orders", "detail": "depth 7"}],
                "features": {},
            },
            "matched_route_count": 1,
            "matched_links": [],
            "unmatched_fe_calls_count": 1,
            "unmatched_be_apis_count": 1,
            "summary": {
                "unified_features": 1,
                "matched_fullstack_routes": 1,
                "unmatched_fe_calls": 1,
                "unmatched_be_apis": 1,
                "total_be_jobs": 1,
                "total_be_graphql": 1,
                "total_tables": 1,
            },
            "unmatched_fe_calls": [{"method": "GET", "url": "/api/old", "file": "src/api/old.ts", "line": 4}],
            "unmatched_be_apis": [{"feature": "orders", "method": "DELETE", "path": "/api/orders/{id}", "file": "app/api/orders.py", "line": 22}],
            "unified_features": {
                "orders": {
                    "key": "orders",
                    "name_hints": ["orders", "订单"],
                    "menu_groups": ["Commerce"],
                    "fe_files": ["src/views/Orders.vue"],
                    "be_files": ["app/api/orders.py", "app/services/order_svc.py"],
                    "fe_pages": [{"path": "/orders", "title": "Orders", "file": "src/views/Orders.vue", "line": 1}],
                    "be_apis": [
                        {
                            "kind": "api",
                            "method": "POST",
                            "path": "/orders",
                            "full_path": "/api/orders",
                            "handler": "create_order",
                            "file": "app/api/orders.py",
                            "line": 10,
                            "tables": {"orders": ["W"]},
                        }
                    ],
                    "be_jobs": [
                        {
                            "kind": "job",
                            "method": "CRON",
                            "path": "0 * * * *",
                            "handler": "reconcile_orders",
                            "file": "app/services/order_svc.py",
                            "line": 40,
                            "tables": {"orders": ["R"]},
                        }
                    ],
                    "be_graphql": [
                        {
                            "kind": "graphql",
                            "method": "QUERY",
                            "path": "orderById",
                            "handler": "orderById",
                            "file": "app/graphql/orders.graphql",
                            "line": 3,
                            "tables": {"orders": ["R"]},
                        }
                    ],
                    "fullstack_links": [
                        {
                            "method": "POST",
                            "fe_url": "/api/orders",
                            "be_path": "/api/orders",
                            "fe_file": "src/api/orders.ts",
                            "fe_line": 5,
                            "fe_handler": "createOrder",
                            "be_file": "app/api/orders.py",
                            "be_line": 10,
                            "be_handler": "create_order",
                        }
                    ],
                    "tables": {"orders": ["R", "W"]},
                    "statuses": ["pending", "paid"],
                    "external_services": ["Stripe"],
                    "depends_on": {},
                    "used_by": {},
                    "coupling": {"fan_in": 0, "fan_out": 0, "max_call_depth": 4, "endpoint_count": 1, "table_count": 1, "job_count": 1, "graphql_count": 1},
                }
            },
        }

    def test_exporters_diff_and_prompt_packets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            out_dir = repo / ".codemap"
            out_dir.mkdir()
            curr = self._make_sample_codemap(repo)
            prev = json.loads(json.dumps(curr))
            prev["health_score"]["score"] = 80
            prev["unified_features"]["legacy"] = {
                "key": "legacy",
                "be_apis": [{"method": "GET", "full_path": "/api/legacy"}],
                "tables": {"legacy_tbl": ["R"]},
            }

            diff = codemap_export.compute_codemap_diff(prev, curr)
            self.assertTrue(diff["has_changes"])
            self.assertEqual(diff["changes"]["features"]["removed"], ["legacy"])
            self.assertEqual(diff["health_score"]["delta"], 8)
            self.assertIn("CODEMAP DIFF", codemap_export.format_diff_report(diff))

            oa = codemap_export.export_openapi(curr)
            self.assertEqual(oa["openapi"], "3.0.3")
            self.assertIn("/api/orders", oa["paths"])
            self.assertIn("post", oa["paths"]["/api/orders"])

            for scope in ("features", "layers", "tables"):
                dot = codemap_export.export_dot(curr, scope=scope)
                self.assertIn("digraph", dot)
                mmd = codemap_export.export_mermaid(curr, scope=scope)
                self.assertTrue(mmd.startswith(("graph ", "flowchart ")))

            for kind in ("features", "endpoints", "tables"):
                csv_out = codemap_export.export_csv(curr, kind=kind)
                self.assertGreaterEqual(len(csv_out.strip().splitlines()), 2)

            sarif = codemap_export.export_sarif(curr, tool_version="1.3.0")
            self.assertEqual(sarif["version"], "2.1.0")
            self.assertEqual(sarif["runs"][0]["tool"]["driver"]["version"], "1.3.0")
            self.assertGreaterEqual(len(sarif["runs"][0]["results"]), 1)

            pkts = codemap_export.build_prompt_packets(curr, out_dir, batch_size=2, missing_only=True)
            self.assertEqual(pkts["packet_count"], 1)
            self.assertEqual(pkts["packets"][0]["features"], ["orders"])

    def test_cli_subcommands_and_serve_security_containment(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "app-repo"
            repo.mkdir()
            (repo / "app" / "api").mkdir(parents=True)
            (repo / "app" / "api" / "orders.py").write_text("def create_order():\n    pass\n", encoding="utf-8")
            (root / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")

            out_dir = repo / ".codemap"
            out_dir.mkdir()
            cm = self._make_sample_codemap(repo)
            (out_dir / "codemap.json").write_text(json.dumps(cm), encoding="utf-8")
            prev = json.loads(json.dumps(cm))
            prev["health_score"]["score"] = 75
            (out_dir / "codemap.prev.json").write_text(json.dumps(prev), encoding="utf-8")
            render.render_all(cm, out_dir, write_bundle=True)

            # --version matches 1.3.0
            ver = _run_cli("--version")
            self.assertEqual(ver.returncode, 0)
            self.assertIn("1.3.0", ver.stdout)

            # init --show --json, init write, skip, --force
            p_show = _run_cli("init", str(repo), "--show", "--json")
            self.assertEqual(p_show.returncode, 0)
            self.assertFalse(json.loads(p_show.stdout)["written"])
            p_init = _run_cli("init", str(repo), "--json")
            self.assertEqual(p_init.returncode, 0)
            self.assertTrue(json.loads(p_init.stdout)["written"])
            p_skip = _run_cli("init", str(repo), "--json")
            self.assertTrue(json.loads(p_skip.stdout)["skipped"])

            # diff, tables, endpoints, prompt, stats, status, doctor
            p_diff = _run_cli("diff", str(repo), "--json")
            self.assertEqual(p_diff.returncode, 0)
            self.assertEqual(json.loads(p_diff.stdout)["health_score"]["delta"], 13)

            p_tbl = _run_cli("tables", str(repo), "orders", "--json")
            self.assertEqual(p_tbl.returncode, 0)
            self.assertEqual(json.loads(p_tbl.stdout)["count"], 1)

            p_ep = _run_cli("endpoints", str(repo), "--method", "POST", "--json")
            self.assertEqual(p_ep.returncode, 0)
            self.assertEqual(json.loads(p_ep.stdout)["count"], 1)

            p_un = _run_cli("endpoints", str(repo), "--unmatched", "--json")
            self.assertEqual(p_un.returncode, 0)
            self.assertEqual(json.loads(p_un.stdout)["unmatched_fe_count"], 1)

            p_pr = _run_cli("prompt", str(repo), "--missing-only", "--json")
            self.assertEqual(p_pr.returncode, 0)
            self.assertEqual(json.loads(p_pr.stdout)["packet_count"], 1)

            p_st = _run_cli("stats", str(repo), "--json")
            self.assertEqual(p_st.returncode, 0)
            self.assertIn("health_score", json.loads(p_st.stdout))

            p_doc = _run_cli("doctor", str(repo), "--json")
            self.assertEqual(p_doc.returncode, 0)
            doc_names = {c["name"] for c in json.loads(p_doc.stdout)["checks"]}
            self.assertTrue({"tomllib", "encoding", "repo.config", "repo.prev_snapshot", "repo.xfg_maps"}.issubset(doc_names))

            # export + unsafe relative --out-file traversal rejection (#90)
            p_exp = _run_cli("export", str(repo), "--format", "openapi")
            self.assertEqual(p_exp.returncode, 0)
            self.assertEqual(json.loads(p_exp.stdout)["openapi"], "3.0.3")

            p_bad_out = _run_cli("export", str(repo), "--format", "dot", "--out-file", "../../../../tmp/evil.dot", cwd=repo)
            self.assertNotEqual(p_bad_out.returncode, 0)

            # register-ide --list --json (#87)
            p_ide = _run_cli("register-ide", "--list", "--json")
            self.assertEqual(p_ide.returncode, 0)
            ide_schemes = {s["scheme"] for s in json.loads(p_ide.stdout)["schemes"]}
            self.assertTrue({"pycharm", "webstorm", "idea", "goland", "rider", "rustrover", "phpstorm", "rubymine"}.issubset(ide_schemes))

            # serve --check --json (#48)
            p_chk = _run_cli("serve", str(repo), "--check", "--json")
            self.assertEqual(p_chk.returncode, 0)
            self.assertTrue(json.loads(p_chk.stdout)["has_viewer"])

            # Real localhost HTTP test for serve containment + symlink escape rejection (#90)
            escape_link = out_dir / "escape.txt"
            try:
                os.symlink(root / "secret.txt", escape_link)
                has_symlink = True
            except OSError:
                has_symlink = False

            self.assertIsNone(codemap_cli._resolve_safe_serve_path(out_dir, "/../secret.txt"))
            self.assertIsNone(codemap_cli._resolve_safe_serve_path(out_dir, "/%2e%2e/secret.txt"))
            if has_symlink:
                self.assertIsNone(codemap_cli._resolve_safe_serve_path(out_dir, "/escape.txt"))

            handler_cls = codemap_cli._make_safe_static_handler(out_dir)
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/codemap.html", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8")
                    self.assertIn("healthScoreGauge", body)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/%2e%2e/secret.txt", timeout=5)
                self.assertEqual(ctx.exception.code, 403)
                if has_symlink:
                    with self.assertRaises(urllib.error.HTTPError) as ctx2:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/escape.txt", timeout=5)
                    self.assertEqual(ctx2.exception.code, 403)
            finally:
                server.shutdown()
                server.server_close()

            # clean --graphs removes CODEMAP_BUNDLE.md & codemap.prev.json while preserving narrative/
            nar_dir = out_dir / "narrative"
            nar_dir.mkdir(exist_ok=True)
            keep_nar = nar_dir / "orders.json"
            keep_nar.write_text('{"zh_name":"订单"}\n', encoding="utf-8")
            p_cln = _run_cli("clean", str(repo), "--graphs", "--json")
            self.assertEqual(p_cln.returncode, 0)
            removed = json.loads(p_cln.stdout)["removed"]
            self.assertIn("CODEMAP_BUNDLE.md", removed)
            self.assertIn("codemap.prev.json", removed)
            self.assertTrue(keep_nar.is_file())


class Round4ValidatorScaffoldRenderViewerXfgIdeTest(unittest.TestCase):
    """#51-#89: Validator, scaffold, render, viewer anchors, xfg_map, open_jetbrains."""

    def test_validator_round4_checks_and_quality_score(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            src = repo / "app" / "orders.py"
            src.parent.mkdir(parents=True)
            src.write_text("def create_order():\n    return True\n", encoding="utf-8")
            out_dir = repo / ".codemap"
            nar_dir = out_dir / "narrative"
            nar_dir.mkdir(parents=True)

            cm = {
                "mode": "single",
                "repo": str(repo),
                "features": {
                    "orders": {
                        "key": "orders",
                        "tables": {"orders": ["R", "W"]},
                    }
                },
            }
            bad_nar = {
                "zh_name": "订单",
                "one_liner": "处理订单申请。",
                "tldr": ["一", "二", "三"],
                "example": "这是一个超过一百个字符而且完全没有句号问号感叹号分号或换行符的超长连续中文句子用来专门验证校验器是否会对难以一口气读完的长难句给出友好的警告提示信息以便作者拆分短句提升可读性效果测试字符串继续加长直到稳定超过一百字门槛",
                "flow": [
                    {
                        "actor": "bad_actor",
                        "title": "提交订单",
                        "desc": "用户提交订单。",
                        "code": [{"symbol": "create_order", "file": "app/orders.py", "line": 1}],
                    },
                    {
                        "kind": "loop",
                        "title": "循环",
                        "steps": [{"kind": "bogus_kind", "actor": "system", "title": "步", "desc": "步。"}],
                    },
                ],
                "key_steps": [
                    {"title": "建单", "plain_desc": "建单", "layer": "invalid_layer", "symbol": "create_order", "file": "app/orders.py", "line": 1},
                    {"title": "缺层", "plain_desc": "缺层", "symbol": "create_order", "file": "app/orders.py", "line": 1},
                ],
                "sequence_mermaid": "sequenceDiagram\n  A->>B: hi\n  alt ok\n    B-->>A: yes",
                "state_machine": {
                    "states": [{"code": "open", "desc": "已开"}],
                    "mermaid": "stateDiagram-v2\n  state s1 {\n    [*] --> open",
                },
                "tables": [{"name": "ghost_table", "ops": "R", "desc": "不存在的表"}],
            }
            (nar_dir / "orders.json").write_text(json.dumps(bad_nar, ensure_ascii=False), encoding="utf-8")
            report = validator.validate_codemap(out_dir, cm)
            self.assertIn("quality_score", report)
            self.assertLess(report["quality_score"], 100)
            fields = {i["field"] for i in report["issues"]}
            self.assertIn("flow[0].actor", fields)
            self.assertIn("flow[1].steps[0].kind", fields)
            self.assertIn("key_steps[0].layer", fields)
            self.assertIn("key_steps[1].layer", fields)
            self.assertIn("sequence_mermaid", fields)
            self.assertIn("state_machine.mermaid", fields)
            self.assertIn("tables", fields)
            self.assertTrue(any(i["field"] == "tables" and "ghost_table" in i["message"] for i in report["issues"]))
            self.assertIn("example", fields)

    def test_scaffold_polyglot_jobs_graphql_and_starter_hints(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "Cargo.toml").write_text('[package]\nname="x"\n', encoding="utf-8")
            (repo / "prisma").mkdir()
            (repo / "prisma" / "schema.prisma").write_text("model A { id Int @id }\n", encoding="utf-8")
            out_dir = repo / ".codemap"
            out_dir.mkdir()
            cm = {
                "mode": "single",
                "repo": str(repo),
                "repo_name": "rust-shop",
                "features": {
                    "billing": {
                        "key": "billing",
                        "files": ["src/routes/billing.rs", "schema/billing.graphql"],
                        "call_chains": [
                            {"kind": "job", "method": "CRON", "path": "0 * * * *", "handler": "settle_bills", "file": "src/jobs/billing.rs", "line": 12},
                            {"kind": "graphql", "method": "QUERY", "path": "invoice", "handler": "invoice", "file": "schema/billing.graphql", "line": 2},
                        ],
                        "tables": {"invoices": ["R", "W"]},
                        "statuses": ["pending", "settled"],
                        "external_services": ["Stripe"],
                    }
                },
            }
            ov = scaffold.build_overview_scaffold(cm)
            self.assertIn("Rust", ov["tech_stack"])
            self.assertIn("Prisma", ov["tech_stack"])
            self.assertIn("GraphQL", ov["tech_stack"])

            feat_sc = scaffold.build_feature_scaffold("billing", cm["features"]["billing"], is_fullstack=False, repo_role="backend")
            self.assertTrue(any(s["symbol"] == "settle_bills" for s in feat_sc["key_steps"]))
            self.assertTrue(any(s["symbol"] == "invoice" for s in feat_sc["key_steps"]))
            self.assertGreaterEqual(len(feat_sc["rules"]), 1)
            self.assertGreaterEqual(len(feat_sc["glossary"]), 1)

    def test_render_health_coupling_mermaid_bundle_and_determinism(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            out1 = repo / "out1"
            out2 = repo / "out2"
            cm = Round4ExportCliSecurityTest()._make_sample_codemap(repo)
            render.render_all(cm, out1, write_bundle=True)
            render.render_all(cm, out2, write_bundle=True)

            mod1 = (out1 / "MODULES.md").read_text(encoding="utf-8")
            mod2 = (out2 / "MODULES.md").read_text(encoding="utf-8")
            self.assertEqual(mod1, mod2)
            self.assertIn("架构健康分", mod1)
            self.assertIn("88/100", mod1)
            self.assertIn("耦合度", mod1)
            self.assertIn("0 * * * *", mod1)
            self.assertIn("orderById", mod1)

            skel = (out1 / "MODULES.skeleton.md").read_text(encoding="utf-8")
            self.assertIn("未匹配前后端路由审计", skel)
            self.assertIn("/api/old", skel)

            flow_md = (out1 / "flows" / "orders.md").read_text(encoding="utf-8")
            self.assertIn("后台异步/定时任务", flow_md)
            self.assertIn("GraphQL", flow_md)

            bundle = (out1 / "CODEMAP_BUNDLE.md").read_text(encoding="utf-8")
            self.assertIn("orders", bundle)
            self.assertTrue((out1 / "codemap.html").is_file())

    def test_xfg_map_polyglot_jobs_graphql_determinism_and_timeout(self) -> None:
        # #81 map_role expansions
        self.assertEqual(xfg_map.map_role("schema/orders.graphql"), "api")
        self.assertEqual(xfg_map.map_role("app/Controllers/OrderController.cs"), "api")
        self.assertEqual(xfg_map.map_role("Data/AppDbContext.cs"), "db")
        self.assertEqual(xfg_map.map_role("app/Http/Controllers/OrderController.php"), "api")
        self.assertEqual(xfg_map.map_role("app/models/order.rb"), "domain")
        self.assertEqual(xfg_map.map_role("src/schema.rs"), "domain")
        self.assertEqual(xfg_map.map_role("app/jobs/sync_worker.py"), "service")

        # #82-#83 jobs & GraphQL in iter_trees, collect_model & doc cards
        cm = {
            "mode": "single",
            "repo_name": "job-demo",
            "features": {
                "billing": {
                    "key": "billing",
                    "files": ["app/jobs/billing_job.py", "schema/billing.graphql"],
                    "call_chains": [
                        {
                            "kind": "job",
                            "method": "CRON",
                            "path": "0 * * * *",
                            "handler": "run_billing",
                            "file": "app/jobs/billing_job.py",
                            "tree": {"symbol": "run_billing", "file": "app/jobs/billing_job.py", "line": 5, "children": []},
                        },
                        {
                            "kind": "graphql",
                            "method": "QUERY",
                            "path": "billStatus",
                            "handler": "billStatus",
                            "file": "schema/billing.graphql",
                            "tree": {"symbol": "billStatus", "file": "schema/billing.graphql", "line": 2, "children": []},
                        },
                    ],
                    "tables": {"bills": ["R", "W"]},
                }
            },
        }
        payload = xfg_map.build_payload(cm, {}, {}, "s5", "billing", None, None)
        doc_bodies = "\n".join(d["body"] for d in payload["docs"])
        self.assertIn("异步任务", doc_bodies)
        self.assertIn("GraphQL", doc_bodies)

        # #84 deterministic build_overview
        payload2 = xfg_map.build_payload(cm, {}, {}, "s5", "billing", None, None)
        self.assertEqual(payload["over"], payload2["over"])

        # #84 CODEMAP_XFG_TIMEOUT handling
        with mock.patch.dict(os.environ, {"CODEMAP_XFG_TIMEOUT": "5"}):
            with mock.patch("xfg_map.shutil.which", return_value="/usr/bin/node"):
                with mock.patch("xfg_map.subprocess.run") as m_run:
                    m_run.side_effect = [
                        subprocess.CompletedProcess(["node", "--version"], 0, "v22.0.0\n", ""),
                        subprocess.TimeoutExpired(["node", "build-map.mjs"], 5),
                    ]
                    with self.assertRaises(SystemExit) as ctx:
                        xfg_map.run_build(Path("a.json"), Path("out"), False, "demo")
                    self.assertIn("timed out", str(ctx.exception))

    def test_open_jetbrains_8_schemes_and_cli_inspection(self) -> None:
        for scheme in ("rider", "rustrover", "phpstorm", "rubymine"):
            self.assertIn(scheme, open_jetbrains.IDE_EXE_MAP)
            self.assertIn(scheme, open_jetbrains.ALL_SCHEMES)
            desktop = open_jetbrains.generate_linux_desktop_entry(scheme)
            self.assertIn(f"x-scheme-handler/{scheme};", desktop)

        listed = open_jetbrains.list_schemes()
        self.assertEqual(len(listed), 8)
        chk_ok = open_jetbrains.check_scheme("rustrover")
        self.assertTrue(chk_ok["supported"])
        chk_bad = open_jetbrains.check_scheme("unknown_ide")
        self.assertFalse(chk_bad["supported"])

        p_bad = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "open_jetbrains.py"), "--check", "unknown_ide", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p_bad.returncode, 2)
        self.assertFalse(json.loads(p_bad.stdout)["supported"])

    def test_viewer_template_round4_anchors_and_offline_guarantee(self) -> None:
        vtext = (ROOT / "templates" / "viewer_template.html").read_text(encoding="utf-8")
        for marker in (
            "healthScoreGauge",
            "diffSummaryBanner",
            "layerDepsCard",
            "cmdPalette",
            "pinFeatBtn",
            "densityBtn",
            "exportOverviewMdBtn",
            "data-svg-zoom-in",
            "data-export-svg",
            "data-fs-subtab",
            "jobsChainsCard",
            "graphqlChainsCard",
            "highlightText",
            "rustrover",
            "rubymine",
            "phpstorm",
            "rider",
        ):
            self.assertIn(marker, vtext)
        # doctor report helper direct test
        rep = doctor.run_doctor()
        self.assertTrue(rep["ok"])


if __name__ == "__main__":
    unittest.main()
