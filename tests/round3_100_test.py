"""Comprehensive regression tests for v1.2.0 Round 3 (100 improvements, #1-#90).

Stdlib-only unittest suite covering:
  - #94: Python / JS / TS / Go / Java / Kotlin / ORM / Frontend extractors (#1-#20)
  - #95: Callgraph pruning, layer classification, linking, impact & CLI/doctor/scaffold (#21-#40)
  - #96: Narrative validator & deterministic Markdown/HTML renderer (#41-#60)
  - #97: Viewer template, xfg_map, IDE/security hardening & timeout resilience (#61-#90)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import callgraph  # noqa: E402
import doctor  # noqa: E402
import extractors  # noqa: E402
import open_jetbrains  # noqa: E402
import render  # noqa: E402
import scaffold  # noqa: E402
import validator  # noqa: E402
import xfg_map  # noqa: E402


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "codemap.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _api_entries(meta: dict, rel_file: str) -> list[dict]:
    return [e for e in meta["entries"].get(rel_file, []) if e.get("kind") == "api"]


class TestRound3Extractors(unittest.TestCase):
    """#94: Python, JS/TS, Go, Java/Kotlin, ORM & Frontend extractor upgrades (#1-#20)."""

    def test_python_router_mounts_methods_annotated_depends_and_statuses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _write(repo, "app/config.py", 'API_V1_STR = "/api/v1"\n')
            _write(
                repo,
                "app/main.py",
                """
from fastapi import FastAPI
from app.routes import orders as orders_mod

app = FastAPI(root_path="/svc")
app.include_router(orders_mod.router, prefix="/v2")
app.add_api_route("/health", health_check, methods=["GET", "HEAD"])

def health_check():
    return {"ok": True}
""",
            )
            _write(
                repo,
                "app/routes/orders.py",
                """
from enum import Enum
from typing import Annotated, Literal
from fastapi import APIRouter, Depends

class OrderStatus(str, Enum):
    DRAFT = "draft"
    PAID = "paid"

StateType = Literal["pending", "settled"]
STATUS_CLOSED: str = "closed"

router = APIRouter("/orders")

@router.route("/submit", methods=["POST", "PUT"])
def submit_order(user: Annotated[dict, Depends(get_current_user)]):
    return user

def get_current_user():
    return {}
""",
            )
            _write(
                repo,
                "app/models.py",
                """
from sqlalchemy import Table, MetaData
audit_tbl = Table("order_audit_log", MetaData())

class OrderModel:
    __tablename__ = "orders_main"

class DjangoOrder:
    class Meta:
        db_table = "django_orders"
""",
            )
            files = ["app/config.py", "app/main.py", "app/routes/orders.py", "app/models.py"]
            meta = extractors.extract_repo_metadata(repo, files, ["app"])

            orders_eps = _api_entries(meta, "app/routes/orders.py")
            methods_paths = {(e["method"], e["full_path"]) for e in orders_eps}
            self.assertIn(("POST", "/api/v1/v2/orders/submit"), methods_paths)
            self.assertIn(("PUT", "/api/v1/v2/orders/submit"), methods_paths)

            dep_edges = meta["depends_edges"]
            self.assertTrue(
                any(fn == "submit_order" and dep == "get_current_user" for _, fn, dep in dep_edges),
                f"Expected Annotated Depends edge, got {dep_edges}",
            )

            statuses = set(meta["file_statuses"].get("app/routes/orders.py", []))
            self.assertTrue({"draft", "paid", "pending", "settled", "closed"}.issubset(statuses))

            main_eps = _api_entries(meta, "app/main.py")
            self.assertTrue(any(e["handler"] == "health_check" and e["method"] == "GET" for e in main_eps))

            tables = meta["file_tables"].get("app/models.py", {})
            self.assertIn("orders_main", tables)
            self.assertIn("order_audit_log", tables)
            self.assertIn("django_orders", tables)

    def test_django_urlpatterns_and_include_mounts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _write(
                repo,
                "proj/urls.py",
                """
from django.urls import include, path
urlpatterns = [
    path("billing/", include("proj.billing.urls")),
]
""",
            )
            _write(
                repo,
                "proj/billing/urls.py",
                """
from django.urls import path, re_path
from . import views

urlpatterns = [
    path("invoices/<int:pk>/", views.invoice_detail),
    re_path(r"^export/$", views.export_csv),
]
""",
            )
            files = ["proj/urls.py", "proj/billing/urls.py"]
            meta = extractors.extract_repo_metadata(repo, files, ["proj"])
            eps = _api_entries(meta, "proj/billing/urls.py")
            paths = {e["full_path"] for e in eps}
            self.assertTrue(any("billing/invoices/<int:pk>" in p for p in paths), f"Got paths: {paths}")
            self.assertTrue(any("billing/export" in p for p in paths), f"Got paths: {paths}")

    def test_flask_add_url_rule(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _write(
                repo,
                "app/web.py",
                """
from flask import Blueprint
bp = Blueprint("users", __name__, url_prefix="/users")
bp.add_url_rule("/profile", view_func=show_profile, methods=["GET", "POST"])
def show_profile():
    return "ok"
""",
            )
            meta = extractors.extract_repo_metadata(repo, ["app/web.py"], ["app"])
            eps = _api_entries(meta, "app/web.py")
            self.assertTrue(any(e["method"] == "POST" and "/users/profile" in e["full_path"] for e in eps))

    def test_express_nextjs_go_java_jaxrs_spring_orm_and_frontend(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            # Express mount + chained .route()
            _write(
                repo,
                "src/app.ts",
                """
import express from 'express';
import itemsRouter from './routes/items';
const app = express();
app.use('/api/items', itemsRouter);
""",
            )
            _write(
                repo,
                "src/routes/items.ts",
                """
import { Router } from 'express';
const router = Router();
router.route('/:id').get(getItem).delete(deleteItem);
export enum ItemStatus { OPEN = 'open', ARCHIVED = 'archived' }
export const ITEM_STATES = { FAST: 'fast', SAFE: 'safe' } as const;
export default router;
""",
            )
            # Next.js App Router + Pages API
            _write(
                repo,
                "src/app/api/orders/[id]/route.ts",
                "export async function GET() { return Response.json({}); }\nexport async function PATCH() { return Response.json({}); }\n",
            )
            _write(
                repo,
                "src/pages/api/ping.ts",
                "export default function handler(req, res) { res.status(200).json({ ok: true }); }\n",
            )
            # Go Chi/Gin group + http.HandleFunc
            _write(
                repo,
                "internal/http/routes.go",
                """
package http
import "net/http"
func Register(r *Router) {
    v1 := r.Group("/api/v1")
    v1.GET("/widgets", listWidgets)
    r.Route("/admin", func(r Router) {
        r.Post("/sync", runSync)
    })
    http.HandleFunc("/healthz", healthHandler)
}
""",
            )
            # Java multi-class + JAX-RS + Spring multi-path/multi-method + enum statuses
            _write(
                repo,
                "src/main/java/com/acme/ApiControllers.java",
                """
package com.acme;
public enum InvoiceState { PENDING, APPROVED, VOIDED }

@Path("/v1/jax")
class JaxController {
    @GET
    @Path("/ping")
    public String jaxPing() { return "pong"; }
}

@RestController
@RequestMapping("/v1/spring")
class SpringController {
    @RequestMapping(value = {"/a", "/b"}, method = {RequestMethod.GET, RequestMethod.POST})
    public String multi() { return "ok"; }
}
""",
            )
            # Prisma + Drizzle + Mongoose + External hints
            _write(
                repo,
                "src/db/schema.ts",
                """
import { pgTable } from 'drizzle-orm/pg-core';
import * as grpc from '@grpc/grpc-js';
export const users = pgTable('app_users', {});
const Order = mongoose.model('Order', orderSchema, 'mongo_orders');
async function run() {
    await prisma.paymentRecord.create({ data: {} });
    await stripe.charges.create({});
    return grpc.credentials.createInsecure();
}
""",
            )
            # Frontend axios.create({baseURL}) + useFetch + ky + createBrowserRouter
            _write(
                repo,
                "src/api/client.ts",
                """
import axios from 'axios';
const api = axios.create({ baseURL: '/api/v1' });
export function fetchOrders() { return api.get('/orders'); }
export function loadProfile() { return useFetch('/api/v1/profile'); }
export function pushMetric() { return ky.post('/api/v1/metrics'); }
""",
            )
            _write(
                repo,
                "src/router.tsx",
                """
import { createBrowserRouter } from 'react-router-dom';
import OrdersPage from './views/OrdersPage';
export const router = createBrowserRouter([
  { path: '/orders', element: <OrdersPage /> },
]);
""",
            )

            files = [
                "src/app.ts",
                "src/routes/items.ts",
                "src/app/api/orders/[id]/route.ts",
                "src/pages/api/ping.ts",
                "internal/http/routes.go",
                "src/main/java/com/acme/ApiControllers.java",
                "src/db/schema.ts",
                "src/api/client.ts",
                "src/router.tsx",
            ]
            meta = extractors.extract_repo_metadata(repo, files, ["src", "internal"])

            # Express mount + chained .route()
            item_eps = _api_entries(meta, "src/routes/items.ts")
            item_pairs = {(e["method"], e["full_path"]) for e in item_eps}
            self.assertIn(("GET", "/api/items/:id"), item_pairs)
            self.assertIn(("DELETE", "/api/items/:id"), item_pairs)
            ts_statuses = set(meta["file_statuses"].get("src/routes/items.ts", []))
            self.assertTrue({"open", "archived", "fast", "safe"}.issubset(ts_statuses))

            # Next.js routes
            next_app_eps = _api_entries(meta, "src/app/api/orders/[id]/route.ts")
            self.assertEqual({e["method"] for e in next_app_eps}, {"GET", "PATCH"})
            self.assertTrue(all(e["full_path"] == "/api/orders/:id" for e in next_app_eps))
            next_page_eps = _api_entries(meta, "src/pages/api/ping.ts")
            self.assertTrue(any(e["full_path"] == "/api/ping" for e in next_page_eps))

            # Go routes
            go_eps = _api_entries(meta, "internal/http/routes.go")
            go_pairs = {(e["method"], e["full_path"]) for e in go_eps}
            self.assertIn(("GET", "/api/v1/widgets"), go_pairs)
            self.assertIn(("POST", "/admin/sync"), go_pairs)
            self.assertTrue(any(p == "/healthz" for _, p in go_pairs))

            # Java multi-class JAX-RS + Spring multi-path/method + enum statuses
            java_eps = _api_entries(meta, "src/main/java/com/acme/ApiControllers.java")
            java_pairs = {(e["method"], e["full_path"]) for e in java_eps}
            self.assertIn(("GET", "/v1/jax/ping"), java_pairs)
            self.assertIn(("GET", "/v1/spring/a"), java_pairs)
            self.assertIn(("POST", "/v1/spring/b"), java_pairs)
            java_statuses = set(meta["file_statuses"].get("src/main/java/com/acme/ApiControllers.java", []))
            self.assertTrue({"PENDING", "APPROVED", "VOIDED"}.issubset(java_statuses))

            # ORM tables + expanded external hints
            db_tables = meta["file_tables"].get("src/db/schema.ts", {})
            self.assertIn("app_users", db_tables)
            self.assertIn("mongo_orders", db_tables)
            self.assertTrue(any("payment" in t.lower() for t in db_tables))
            ext_hints = meta["file_externals"].get("src/db/schema.ts", [])
            self.assertTrue(any("支付" in x or "Stripe" in x for x in ext_hints), f"Got externals: {ext_hints}")
            self.assertTrue(any("gRPC" in x for x in ext_hints), f"Got externals: {ext_hints}")

            # Frontend HTTP calls + createBrowserRouter
            fe_calls = [e for e in meta["entries"].get("src/api/client.ts", []) if e.get("kind") == "call"]
            fe_urls = {(c["method"], c["path"]) for c in fe_calls}
            self.assertIn(("GET", "/api/v1/orders"), fe_urls)
            self.assertIn(("GET", "/api/v1/profile"), fe_urls)
            self.assertIn(("POST", "/api/v1/metrics"), fe_urls)

            all_pages = [e for es in meta["entries"].values() for e in es if e.get("kind") == "page"]
            self.assertTrue(any(r["path"] == "/orders" for r in all_pages), f"Got pages: {all_pages}")


class TestRound3CallgraphAndCli(unittest.TestCase):
    """#95: Callgraph pruning/linking/impact & CLI/doctor/scaffold (#21-#40)."""

    def test_layer_classification_kotlin_url_norm_and_sibling_pairing(self) -> None:
        # #22 Kotlin src/main/kotlin root detection & layer formatting
        kt_path = "billing/src/main/kotlin/com/acme/billing/controller/BillController.kt"
        roots = callgraph.detect_roots([kt_path])
        self.assertIn("billing/src/main/kotlin", roots)
        layer, _ = callgraph.layer_of(kt_path, "billing/src/main/kotlin")
        self.assertIn("controller", layer)

        # #23 Expanded layer role classification
        self.assertEqual(callgraph.classify_layer_role("app/api/orders", "app/api/orders/route.ts"), "api")
        self.assertEqual(callgraph.classify_layer_role("src/modules/auth", "src/modules/auth/auth.controller.ts"), "api")
        self.assertEqual(callgraph.classify_layer_role("src/routes", "src/routes/home/+page.svelte"), "frontend")
        self.assertEqual(callgraph.classify_layer_role("internal/handler", "internal/handler/order.go"), "api")

        # #26 URL template normalization
        self.assertEqual(callgraph.normalize_url_template("/api/v3/users/<int:id>/posts/[slug]"), "/users/{param}/posts/{param}")
        self.assertEqual(callgraph.normalize_url_template("/api/docs/[...slug]"), "/docs/{param}")
        self.assertEqual(callgraph.normalize_url_template("/api/files/*filepath"), "/files/{param}")

        # #25 Monorepo/Gradle sibling detection
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "demo-api" / "build.gradle.kts").parent.mkdir(parents=True)
            (ws / "demo-api" / "build.gradle.kts").write_text("// gradle\n", encoding="utf-8")
            (ws / "demo-web" / "package.json").parent.mkdir(parents=True)
            (ws / "demo-web" / "package.json").write_text('{"dependencies":{"vue":"^3.0.0"}}', encoding="utf-8")
            fe, be = callgraph.detect_sibling_pair(ws / "demo-api")
            self.assertEqual(fe, (ws / "demo-web").resolve())
            self.assertEqual(be, (ws / "demo-api").resolve())

    def test_kotlin_go_same_dir_pruning_index_tsx_barrel_and_circular_layer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            gdir = repo / "graph"
            gdir.mkdir()
            _write(repo, "internal/service/a.go", "package service\nfunc RunA() { helperB() }\n")
            _write(repo, "internal/service/b.go", "package service\nfunc helperB() {}\n")
            _write(repo, "src/ui/index.tsx", "export * from './Button';\n")
            _write(repo, "src/ui/Button.tsx", "export function Btn() {}\n")
            _write(repo, "src/ui/Page.tsx", "import { Btn } from './index';\nexport function Page() { Btn(); }\n")
            _write(repo, "internal/repo/r.go", "package repo\nfunc Save() {}\n")

            graph = {
                "nodes": [
                    {"id": "f_a", "label": "a.go", "file_type": "code", "source_file": "internal/service/a.go"},
                    {"id": "f_b", "label": "b.go", "file_type": "code", "source_file": "internal/service/b.go"},
                    {"id": "f_r", "label": "r.go", "file_type": "code", "source_file": "internal/repo/r.go"},
                    {"id": "fn_a", "label": "RunA()", "source_file": "internal/service/a.go", "source_line": 2},
                    {"id": "fn_b", "label": "helperB()", "source_file": "internal/service/b.go", "source_line": 2},
                    {"id": "fn_r", "label": "Save()", "source_file": "internal/repo/r.go", "source_line": 2},
                    {"id": "f_idx", "label": "index.tsx", "file_type": "code", "source_file": "src/ui/index.tsx"},
                    {"id": "f_btn", "label": "Button.tsx", "file_type": "code", "source_file": "src/ui/Button.tsx"},
                    {"id": "f_pg", "label": "Page.tsx", "file_type": "code", "source_file": "src/ui/Page.tsx"},
                    {"id": "fn_pg", "label": "Page()", "source_file": "src/ui/Page.tsx", "source_line": 2},
                    {"id": "fn_btn", "label": "Btn()", "source_file": "src/ui/Button.tsx", "source_line": 1},
                ],
                "links": [
                    {"source": "fn_a", "target": "fn_b", "relation": "calls"},
                    {"source": "f_a", "target": "f_r", "relation": "imports"},
                    {"source": "f_r", "target": "f_a", "relation": "imports"},
                    {"source": "f_pg", "target": "f_idx", "relation": "imports"},
                    {"source": "f_idx", "target": "f_btn", "relation": "imports"},
                    {"source": "fn_pg", "target": "fn_btn", "relation": "calls"},
                ],
            }
            (gdir / "graph.json").write_text(json.dumps(graph), encoding="utf-8")
            analysis = callgraph.analyze_single_repo(repo, gdir, excludes=[])

            self.assertEqual(analysis["totals"]["pruned_ghost_edges"], 0)
            self.assertTrue(any(s["kind"] == "circular_layer" for s in analysis["smells"]))

            codemap_data = {
                "mode": "single",
                "repo": str(repo),
                "file_to_feature": {
                    "internal/service/a.go": "service",
                    "internal/service/b.go": "service",
                },
                "features": {
                    "service": {
                        "files": ["internal/service/a.go", "internal/service/b.go"],
                        "tables": {"orders": ["R", "W"]},
                        "call_chains": [],
                    }
                },
            }
            imp = callgraph.query_impact(gdir, "helperB", codemap_data, depth=3)
            self.assertTrue(any(s["symbol"] == "RunA" for s in imp["impacted_symbols"]))
            self.assertIn("orders", imp["impacted_tables"])

    def test_fullstack_linking_verb_guard_proxy_strip_and_unmatched_counts(self) -> None:
        fe_data = {
            "repo": "/tmp/fe",
            "repo_name": "demo-web",
            "git": {"branch": "main", "commit": "abc1234", "dirty": ""},
            "features": {
                "orders": {
                    "files": ["src/api/orders.ts"],
                    "name_hints": ["Orders"],
                    "menu_groups": [],
                    "fe_pages": [],
                    "call_chains": [],
                    "entries": [
                        {"kind": "call", "method": "DELETE", "path": "/api/orders/1", "handler": "delOrder", "file": "src/api/orders.ts", "line": 10},
                        {"kind": "call", "method": "GET", "path": "/proxy/orders", "handler": "listOrders", "file": "src/api/orders.ts", "line": 20},
                        {"kind": "call", "method": "POST", "path": "/api/unmatched-fe", "handler": "orphanFe", "file": "src/api/orders.ts", "line": 30},
                    ],
                }
            },
            "other_modules": {},
            "totals": {"code_files": 1, "nodes": 1, "pruned_ghost_edges": 0},
            "layers": {},
            "smells": [],
        }
        be_data = {
            "repo": "/tmp/be",
            "repo_name": "demo-api",
            "git": {"branch": "main", "commit": "def5678", "dirty": ""},
            "features": {
                "orders": {
                    "files": ["app/api/orders.py"],
                    "name_hints": ["Orders"],
                    "tables": {"orders": ["R"]},
                    "statuses": [],
                    "external_services": [],
                    "call_chains": [
                        {
                            "kind": "api",
                            "method": "GET",
                            "path": "/orders/{id}",
                            "full_path": "/api/orders/{id}",
                            "norm_path": "/orders/{param}",
                            "handler": "get_order",
                            "file": "app/api/orders.py",
                            "line": 5,
                        },
                        {
                            "kind": "api",
                            "method": "GET",
                            "path": "/orders",
                            "full_path": "/api/orders",
                            "norm_path": "/orders",
                            "handler": "list_orders",
                            "file": "app/api/orders.py",
                            "line": 15,
                        },
                    ],
                }
            },
            "other_modules": {},
            "totals": {"code_files": 1, "nodes": 1, "pruned_ghost_edges": 0},
            "layers": {},
            "smells": [],
        }
        fs = callgraph.link_fullstack_repos(fe_data, be_data)
        self.assertEqual(fs["matched_route_count"], 1)
        self.assertEqual(fs["unmatched_fe_calls_count"], 2)
        self.assertEqual(fs["unmatched_be_apis_count"], 1)

    def test_cli_version_list_search_stats_check_clean_trace_doctor_scaffold_and_corrupt_json(self) -> None:
        # #31 --version
        ver = _run_cli("--version")
        self.assertEqual(ver.returncode, 0)
        manifest_ver = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["version"]
        self.assertIn(manifest_ver, ver.stdout)

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _write(repo, "app/routes/orders.py", "def create_order():\n    return save_order()\n")
            _write(repo, "app/services/order_svc.py", "def save_order():\n    return 'ok'\n")
            out_dir = repo / ".codemap"
            out_dir.mkdir(parents=True)
            cm = {
                "mode": "single",
                "repo": str(repo),
                "repo_name": "demo",
                "repo_role": "backend",
                "generated_at": "2026-12-26 00:00",
                "git": {"branch": "main", "commit": "abc1234", "dirty": ""},
                "file_to_feature": {
                    "app/routes/orders.py": "orders",
                    "app/services/order_svc.py": "orders",
                },
                "totals": {"code_files": 2, "nodes": 5, "pruned_ghost_edges": 2},
                "layers": {"app/routes": {"file_count": 1, "role": "api"}, "app/services": {"file_count": 1, "role": "service"}},
                "smells": [{"kind": "god_file", "file": "app/routes/orders.py", "detail": "big"}],
                "features": {
                    "orders": {
                        "name_hints": ["订单"],
                        "menu_groups": ["交易"],
                        "files": ["app/routes/orders.py", "app/services/order_svc.py"],
                        "tables": {"orders": ["R", "W"]},
                        "statuses": ["pending", "paid"],
                        "external_services": ["Stripe"],
                        "call_chains": [
                            {
                                "kind": "api",
                                "method": "POST",
                                "path": "/orders",
                                "full_path": "/api/v1/orders",
                                "handler": "create_order",
                                "file": "app/routes/orders.py",
                                "line": 1,
                                "tree": {
                                    "symbol": "create_order",
                                    "role": "api",
                                    "file": "app/routes/orders.py",
                                    "line": 1,
                                    "children": [
                                        {"symbol": "save_order", "role": "service", "file": "app/services/order_svc.py", "line": 1, "children": []}
                                    ],
                                },
                            }
                        ],
                    }
                },
            }
            (out_dir / "codemap.json").write_text(json.dumps(cm), encoding="utf-8")

            # #39 scaffold produces starter sequence_mermaid, state_machine.mermaid, and stack tags
            sc = scaffold.generate_scaffolds(out_dir, cm)
            self.assertIn("orders.json", sc["created"])
            ov = json.loads((out_dir / "narrative" / "_overview.json").read_text(encoding="utf-8"))
            self.assertIn("Python", ov["tech_stack"])
            ord_nar = json.loads((out_dir / "narrative" / "orders.json").read_text(encoding="utf-8"))
            self.assertIn("sequenceDiagram", ord_nar.get("sequence_mermaid", ""))
            self.assertIn("stateDiagram-v2", ord_nar.get("state_machine", {}).get("mermaid", ""))

            # #32 list --json
            r_list = _run_cli("list", str(repo), "--json")
            self.assertEqual(r_list.returncode, 0, r_list.stderr)
            list_data = json.loads(r_list.stdout)
            self.assertEqual(list_data["count"], 1)
            self.assertEqual(list_data["features"][0]["key"], "orders")
            self.assertEqual(list_data["features"][0]["status"], "draft")

            # #33 search --json
            r_search = _run_cli("search", "create_order", "--repo", str(repo), "--json")
            self.assertEqual(r_search.returncode, 0, r_search.stderr)
            search_data = json.loads(r_search.stdout)
            self.assertGreaterEqual(search_data["count"], 1)

            # #34 stats --json
            r_stats = _run_cli("stats", str(repo), "--json")
            self.assertEqual(r_stats.returncode, 0, r_stats.stderr)
            stats_data = json.loads(r_stats.stdout)
            self.assertEqual(stats_data["code_files"], 2)
            self.assertEqual(stats_data["pruned_ghosts"], 2)
            self.assertEqual(stats_data["tables"], 1)

            # #35 check --strict fails on draft, non-strict passes
            r_chk_strict = _run_cli("check", str(repo), "--strict", "--json")
            self.assertEqual(r_chk_strict.returncode, 1)
            r_chk = _run_cli("check", str(repo), "--json")
            self.assertEqual(r_chk.returncode, 0, r_chk.stderr)

            # #37 trace --tables-only --limit 1
            r_tr = _run_cli("trace", "orders", "--repo", str(repo), "--tables-only", "--limit", "1")
            self.assertEqual(r_tr.returncode, 0, r_tr.stderr)
            self.assertIn("orders[R/W]", r_tr.stdout)
            self.assertNotIn("Backend Endpoints", r_tr.stdout)

            # #38 doctor <repo> --json
            r_doc = _run_cli("doctor", str(repo), "--json")
            self.assertEqual(r_doc.returncode, 0, r_doc.stderr)
            doc_data = json.loads(r_doc.stdout)
            self.assertTrue(any(c["name"] == "repo.codemap" and c["status"] == "ok" for c in doc_data["checks"]))

            # #36 clean --dry-run and real clean preserve narrative/
            (out_dir / "MODULES.md").write_text("# hi\n", encoding="utf-8")
            (out_dir / "xfg").mkdir()
            (out_dir / "xfg" / "a.html").write_text("x", encoding="utf-8")
            r_dry = _run_cli("clean", str(repo), "--dry-run", "--json")
            self.assertEqual(r_dry.returncode, 0)
            self.assertTrue((out_dir / "MODULES.md").exists())
            r_clean = _run_cli("clean", str(repo), "--json")
            self.assertEqual(r_clean.returncode, 0)
            self.assertFalse((out_dir / "MODULES.md").exists())
            self.assertFalse((out_dir / "xfg").exists())
            self.assertTrue((out_dir / "narrative" / "orders.json").exists())

            # #40 corrupt codemap.json gives clean non-zero error (no raw traceback)
            (out_dir / "codemap.json").write_text("{broken json", encoding="utf-8")
            r_bad = _run_cli("stats", str(repo))
            self.assertNotEqual(r_bad.returncode, 0)
            self.assertNotIn("Traceback", r_bad.stderr)


class TestRound3ValidatorAndRender(unittest.TestCase):
    """#96: Validator quality/grounding rules & Render TOC/nav/determinism (#41-#60)."""

    def test_validator_new_rules_and_summary_by_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _write(repo, "app/svc.py", "def real_handler():\n    return 1\n")
            out_dir = repo / ".codemap"
            nar_dir = out_dir / "narrative"
            nar_dir.mkdir(parents=True)

            cm = {
                "mode": "single",
                "repo": str(repo),
                "features": {"orders": {"files": ["app/svc.py"], "tables": {}, "call_chains": []}},
            }
            (nar_dir / "_overview.json").write_text(
                json.dumps({"title": "Demo", "summary": "ok", "tech_stack": ["Python"]}), encoding="utf-8"
            )
            bad_feature = {
                "zh_name": "订单",
                "one_liner": "超" * 130,
                "tldr": ["只有一条"],
                "example": "这里直接调用了 get_order_info() 来查单",
                "flow": [
                    {
                        "title": "TODO: 补全",
                        "desc": "提交订单",
                        "code": [{"symbol": "ghost_symbol_xyz", "file": "app/svc.py", "line": 1}],
                    }
                ],
                "rules": [
                    {"title": "重复规则", "desc": "第一条"},
                    {"title": "重复规则", "desc": "第二条"},
                ],
                "pitfalls": [
                    {"title": "踩坑A", "desc": "说明1"},
                    {"title": "踩坑A", "desc": "说明2"},
                ],
                "glossary": [
                    {"term": "订单", "plain": "订单"},
                    {"term": "订单", "plain": "重复词条"},
                ],
                "state_machine": {"states": [{"code": "open", "desc": ""}], "mermaid": "stateDiagram-v2\n  open"},
                "sequence_mermaid": "sequenceDiagram\n  participant A\n",
                "tables": [{"name": "orders", "ops": "BADOP", "desc": ""}],
            }
            (nar_dir / "orders.json").write_text(json.dumps(bad_feature, ensure_ascii=False), encoding="utf-8")

            report = validator.validate_codemap(out_dir, cm)
            self.assertIn("summary_by_file", report)
            self.assertIn("draft_files", report)
            fields = {i["field"] for i in report["issues"]}
            messages = " ".join(i["message"] for i in report["issues"])

            self.assertIn("one_liner", fields)
            self.assertIn("tldr", fields)
            self.assertIn("example", fields)
            self.assertIn("sequence_mermaid", fields)
            self.assertIn("state_machine.mermaid", fields)
            self.assertIn("ghost_symbol_xyz", messages)
            self.assertIn("TODO", messages)
            self.assertIn("BADOP", messages)
            self.assertIn("duplicate", messages.lower())

    def test_render_toc_draft_badges_nav_deps_mermaid_escaping_and_determinism(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            nar_dir = out_dir / "narrative"
            nar_dir.mkdir(parents=True)
            (nar_dir / "_overview.json").write_text(
                json.dumps({"title": "Demo App", "summary": "Overview", "tech_stack": ["Python"]}, ensure_ascii=False),
                encoding="utf-8",
            )
            (nar_dir / "alpha.json").write_text(
                json.dumps(
                    {
                        "_draft": True,
                        "zh_name": "模块A",
                        "one_liner": "模块A说明",
                        "tldr": ["1", "2", "3"],
                        "flow": [{"title": "步1", "desc": "含`反引号`内容", "code": [{"symbol": "fn`a", "file": "a.py", "line": 1}]}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (nar_dir / "beta.json").write_text(
                json.dumps(
                    {
                        "zh_name": "模块B",
                        "one_liner": "模块B说明",
                        "tldr": ["1", "2", "3"],
                        "flow": [{"title": "步1", "desc": "正常步骤", "code": []}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            cm = {
                "mode": "single",
                "repo": "/tmp/demo",
                "repo_name": "demo",
                "repo_role": "backend",
                "generated_at": "2026-12-26 00:00",
                "git": {"branch": "main", "commit": "abc1234", "dirty": ""},
                "totals": {"code_files": 2, "nodes": 10, "pruned_ghost_edges": 1},
                "layers": {"app": {"file_count": 2, "symbol_count": 10, "role": "service"}},
                "smells": [],
                "features": {
                    "beta": {
                        "files": ["b.py"],
                        "file_count": 1,
                        "tables": {"t_b": ["R"]},
                        "call_chains": [],
                        "depends_on": {"alpha": 2},
                        "used_by": {},
                    },
                    "alpha": {
                        "files": ["a.py"],
                        "file_count": 1,
                        "tables": {f"tbl_{i:02d}": ["R"] for i in range(65)},
                        "call_chains": [],
                        "depends_on": {},
                        "used_by": {"beta": 2},
                    },
                },
            }

            view1 = render.render_all(cm, out_dir, stale_features=[])
            modules_md1 = (out_dir / "MODULES.md").read_text(encoding="utf-8")
            alpha_md1 = (out_dir / "flows" / "alpha.md").read_text(encoding="utf-8")
            beta_md1 = (out_dir / "flows" / "beta.md").read_text(encoding="utf-8")
            html1 = (out_dir / "codemap.html").read_text(encoding="utf-8")

            # #51 TOC + #52 draft badges + #59 feature deps mermaid + #57 truncation notice + #58 trailing newline
            self.assertIn("快速导航", modules_md1)
            self.assertIn("草稿", modules_md1)
            self.assertIn("graph LR", modules_md1)
            self.assertIn("此处展示前 60 条", modules_md1)
            self.assertTrue(modules_md1.endswith("\n"))

            # #53 breadcrumb & prev/next nav + #54 cross-module links + #56 _md_code backtick safety
            self.assertIn("[← 返回全局模块地图](../MODULES.md)", alpha_md1)
            self.assertIn("下一个：模块B", alpha_md1)
            self.assertIn("[模块B (beta)](beta.md)", alpha_md1)
            self.assertIn("上一个：模块A", beta_md1)
            self.assertIn("[模块A (alpha)](alpha.md)", beta_md1)
            self.assertIn("``fn`a · a.py:1``", alpha_md1)

            # #55 coverage metrics
            self.assertEqual(view1["metrics"]["draft_features"], 1)
            self.assertEqual(view1["metrics"]["narrated_features"], 2)

            # #60 deterministic byte-identical re-render even when input key order changes
            cm_reordered = dict(cm)
            cm_reordered["features"] = {
                "alpha": cm["features"]["alpha"],
                "beta": cm["features"]["beta"],
            }
            render.render_all(cm_reordered, out_dir, stale_features=[])
            self.assertEqual(modules_md1, (out_dir / "MODULES.md").read_text(encoding="utf-8"))
            self.assertEqual(alpha_md1, (out_dir / "flows" / "alpha.md").read_text(encoding="utf-8"))
            self.assertEqual(html1, (out_dir / "codemap.html").read_text(encoding="utf-8"))


class TestRound3ViewerXfgAndSecurity(unittest.TestCase):
    """#97: Viewer template, xfg_map, IDE/security hardening & doctor/timeout (#61-#90)."""

    def test_viewer_template_contains_round3_features(self) -> None:
        html = (ROOT / "templates" / "viewer_template.html").read_text(encoding="utf-8")
        for token in (
            ".nav-dot.draft",
            "__ATTENTION__",
            'id="helpBtn"',
            'id="helpModal"',
            'id="toggleAllEndpoints"',
            'id="copyLinkBtn"',
            'id="exportFeatMdBtn"',
            "function featureToMarkdown(",
            "function renderFeatureDepsSVG(",
            'id="backToTopBtn"',
            'aria-current="page"',
            'role="tabpanel"',
            "nextSvgUid",
            '<option value="goland">',
        ):
            self.assertIn(token, html, f"viewer_template.html missing {token!r}")

    def test_xfg_map_enhancements(self) -> None:
        # #72 multi-lang map_role
        self.assertEqual(xfg_map.map_role("src/modules/auth/auth.controller.ts"), "api")
        self.assertEqual(xfg_map.map_role("src/app/api/orders/route.ts"), "api")
        self.assertEqual(xfg_map.map_role("internal/handler/order.go"), "api")
        self.assertEqual(xfg_map.map_role("internal/repo/order_repo.go"), "db")
        self.assertEqual(xfg_map.map_role("src/routes/orders/+page.svelte"), "frontend")

        # #77 _parse_numstat_path rename notation
        self.assertEqual(xfg_map._parse_numstat_path("src/{old => new}/app.py"), "src/new/app.py")
        self.assertEqual(xfg_map._parse_numstat_path("a/old.py => b/new.py"), "b/new.py")
        self.assertEqual(xfg_map._parse_numstat_path("app/main.go"), "app/main.go")

        # #73 custom yes/no labels + #74 string pitfalls (up to 2) + #75 DB participant + #78 API/page tags
        model = {
            "focus_key": "orders",
            "zh_name": "订单",
            "primary_link": None,
            "primary_raw": {
                "file": "internal/handler/order.go",
                "symbol": "CreateOrder",
                "children": [
                    {
                        "file": "internal/service/order.go",
                        "symbol": "Process",
                        "children": [
                            {"file": "internal/repo/order.go", "symbol": "Insert", "children": []}
                        ],
                    }
                ],
            },
            "narrative": {
                "zh_name": "订单",
                "flow": [
                    {"kind": "decision", "question": "库存够吗", "yes": "锁库存", "no": "返回缺货", "yes_label": "充足", "no_label": "不足"},
                ],
                "pitfalls": [
                    "字符串踩坑一：注意超时",
                    {"title": "踩坑二", "desc": "注意幂等"},
                    {"title": "踩坑三", "desc": "超出上限"},
                ],
            },
            "classes": [
                {"id": "C_API", "token": "C_API", "name": "OrderApi", "file": "internal/handler/order.go", "role": "api", "symbols": ["CreateOrder"], "methods": [], "status": None},
                {"id": "C_SVC", "token": "C_SVC", "name": "OrderSvc", "file": "internal/service/order.go", "role": "service", "symbols": ["Process"], "methods": [], "status": None},
                {"id": "C_REPO", "token": "C_REPO", "name": "OrderRepo", "file": "internal/repo/order.go", "role": "db", "symbols": ["Insert"], "methods": [], "status": None},
                {"id": "T_ORDERS", "token": "T_ORDERS", "name": "orders", "file": "", "role": "table", "symbols": [], "methods": [], "status": None},
            ],
            "edges": [("C_API", "C_SVC"), ("C_SVC", "C_REPO")],
            "tables": {"orders": ["R", "W"]},
            "externals": [],
            "file_apis": {"internal/handler/order.go": ["POST /api/orders"]},
            "file_pages": {},
            "order_paths": ["internal/handler/order.go", "internal/service/order.go", "internal/repo/order.go"],
        }
        styles = {"C_API": "entry", "C_SVC": "core", "C_REPO": "core", "T_ORDERS": "db"}
        flow_mmd = xfg_map.build_flow(model, styles, "s5")
        self.assertIn("|充足|", flow_mmd)
        self.assertIn("|不足|", flow_mmd)
        self.assertIn("字符串踩坑一", flow_mmd)
        self.assertIn("踩坑二", flow_mmd)

        seq_mmd = xfg_map.build_sequence(model, styles)
        self.assertIn("participant DB as", seq_mmd)
        self.assertIn("Repo->>DB:", seq_mmd)

        style_tuples = {cid: (cls, "复用", "r") for cid, cls in styles.items()}
        _, docs = xfg_map.build_docs_and_tree(model, style_tuples, "s5", None)
        api_doc = next(d for d in docs if d["f"] == "internal/handler/order.go")
        self.assertIn("POST /api/orders", api_doc["body"])

        # #76 S2/S4 changed-first tour ordering
        classes_diff = [
            {"id": "C_NEIGHBOR", "token": "C_NEIGHBOR", "name": "OldNeighbor", "file": "a.go", "role": "service", "symbols": [], "methods": [], "status": None},
            {"id": "C_CHANGED", "token": "C_CHANGED", "name": "ChangedHandler", "file": "b.go", "role": "api", "symbols": [], "methods": [], "status": "M"},
        ]
        tour_s2 = xfg_map.build_tour(
            classes_diff,
            "s2",
            model,
            {"files": {"b.go": {"status": "M", "add": 5, "del": 1}}, "baseline": "v1.0", "migrations": []},
        )
        tree_stops = [st["tree"] for st in tour_s2 if st.get("tree")]
        self.assertEqual(tree_stops[0], "ChangedHandler")

        # #80 _read_json_object clean SystemExit on corrupt JSON
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            bad.write_text("{corrupt", encoding="utf-8")
            with self.assertRaises(SystemExit):
                xfg_map._read_json_object(bad, "map data")

    def test_open_jetbrains_hardening_desktop_entry_and_doctor_chrome_env(self) -> None:
        # #82 Linux .desktop generator + goland support (#81)
        entry = open_jetbrains.generate_linux_desktop_entry("goland", python_exe="/usr/bin/python3")
        self.assertIn("[Desktop Entry]", entry)
        self.assertIn("MimeType=x-scheme-handler/goland;", entry)
        with self.assertRaises(ValueError):
            open_jetbrains.generate_linux_desktop_entry("evilscheme")

        # #83 control character rejection & unknown scheme guard
        self.assertTrue(open_jetbrains._rejects_ide_path("/tmp/foo\nbar.py"))
        self.assertTrue(open_jetbrains._rejects_ide_path("/tmp/foo\rbar.py"))
        self.assertEqual(open_jetbrains.handle_uri("javascript://open?file=/etc/passwd"), 1)

        # #84 ensure_git_exclude OSError resilience
        with tempfile.TemporaryDirectory() as td:
            fake_repo = Path(td)
            (fake_repo / ".git").mkdir()
            with mock.patch.object(Path, "mkdir", side_effect=PermissionError("read-only")):
                self.assertFalse(callgraph.ensure_git_exclude(fake_repo))

        # #85 CODEMAP_AST_TIMEOUT parsing & TimeoutExpired handling
        with mock.patch.dict(os.environ, {"CODEMAP_AST_TIMEOUT": "120"}):
            self.assertEqual(callgraph._ast_timeout_seconds(), 120)
        with mock.patch.dict(os.environ, {"CODEMAP_AST_TIMEOUT": "0"}):
            self.assertIsNone(callgraph._ast_timeout_seconds())
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired(["uvx"], 1)):
            with self.assertRaises(SystemExit) as ctx:
                callgraph.run_cmd(["uvx", "graphifyy"], timeout=1)
            self.assertIn("timed out", str(ctx.exception))

        # #86 doctor CODEMAP_CHROME override
        with tempfile.TemporaryDirectory() as td:
            fake_chrome = Path(td) / "fake-chrome"
            fake_chrome.write_text("#!/bin/sh\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEMAP_CHROME": str(fake_chrome)}):
                self.assertEqual(doctor.find_chrome_binary(), str(fake_chrome))


if __name__ == "__main__":
    unittest.main()
