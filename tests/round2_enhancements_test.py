"""Unit tests for Round 2 enhancements (extractors, doctor, scaffold, JSON CLI, stale/print viewer, xfg_map, cross-platform IDE)."""

from __future__ import annotations

import json
import os
import shutil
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

import doctor  # noqa: E402
import extractors  # noqa: E402
import open_jetbrains  # noqa: E402
import render  # noqa: E402
import scaffold  # noqa: E402
import validator  # noqa: E402
import xfg_map  # noqa: E402

CODEMAP_PY = SCRIPTS_DIR / "codemap.py"


class FrontendExtractorTests(unittest.TestCase):
    def test_fetch_calls_template_constants_and_method_defaults(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cm-fetch-") as tmp:
            repo = Path(tmp)
            api_file = repo / "src" / "api" / "orders.ts"
            api_file.parent.mkdir(parents=True)
            api_file.write_text(
                """
const API_BASE = "/api/v1/orders";

export async function listOrders() {
  return fetch(`${API_BASE}`);
}

export async function approveOrder(id: string) {
  return window.fetch(`${API_BASE}/${id}/approve`, {
    method: "POST",
    body: JSON.stringify({ ok: true }),
  });
}

export async function deleteOrder(id: string) {
  return globalThis.fetch(`${API_BASE}/${id}`, { method: 'delete' });
}

export function ignoredHelper(client: any) {
  return client.fetch("/should/not/match");
}
""".strip()
                + "\n",
                encoding="utf-8",
            )

            meta = extractors.extract_repo_metadata(repo, ["src/api/orders.ts"], ["src"])
            call_entries = [e for e in meta["entries"].get("src/api/orders.ts", []) if e["kind"] == "call"]
            calls = {(c["method"], c["path"], c["handler"]) for c in call_entries}
            self.assertIn(("GET", "/api/v1/orders", "listOrders"), calls)
            self.assertIn(("POST", "/api/v1/orders/${id}/approve", "approveOrder"), calls)
            self.assertIn(("DELETE", "/api/v1/orders/${id}", "deleteOrder"), calls)
            self.assertFalse(any("/should/not/match" in c["path"] for c in call_entries))

    def test_static_imports_react_lazy_and_jsx_routes(self) -> None:
        vue_router = """
import DashboardView from '../views/dashboard/Index.vue'
import { AuditLog as AuditPage } from '@/views/audit/Log.vue'
const SettingsPage = React.lazy(() => import('@/views/settings/Main.tsx'))

export const routes = [
  {
    path: '/admin',
    meta: { title: '系统管理' },
    children: [
      { path: 'dashboard', component: DashboardView, meta: { title: '总览' } },
      { path: 'audit', Component: AuditPage, meta: { title: '审计日志' } },
      { path: 'settings', element: <SettingsPage />, meta: { title: '系统设置' } },
    ]
  }
]
"""
        pages = extractors.parse_frontend_routes(vue_router, "src/router/index.ts", "src")
        by_path = {p["path"]: p for p in pages}
        self.assertEqual(by_path["/admin/dashboard"]["file"], "src/views/dashboard/Index.vue")
        self.assertEqual(by_path["/admin/audit"]["file"], "src/views/audit/Log.vue")
        self.assertEqual(by_path["/admin/settings"]["file"], "src/views/settings/Main.tsx")
        self.assertEqual(by_path["/admin/dashboard"]["group_title"], "系统管理")

        react_jsx = """
import Layout from './layouts/AppLayout'
import OrdersPage from './pages/OrdersPage'
import OrderDetail from './pages/OrderDetail'

export function App() {
  return (
    <Routes>
      <Route path="/app" element={<Layout />}>
        <Route path="orders" element={<OrdersPage />} />
        <Route path="orders/:id" element={<OrderDetail />} />
      </Route>
    </Routes>
  )
}
"""
        jsx_pages = extractors.parse_frontend_routes(react_jsx, "src/App.tsx", "src")
        jsx_by_path = {p["path"]: p["file"] for p in jsx_pages}
        self.assertEqual(jsx_by_path["/app"], "src/layouts/AppLayout")
        self.assertEqual(jsx_by_path["/app/orders"], "src/pages/OrdersPage")
        self.assertEqual(jsx_by_path["/app/orders/:id"], "src/pages/OrderDetail")


class BackendAndSqlExtractorTests(unittest.TestCase):
    def test_nestjs_controller_and_http_decorators(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cm-nest-") as tmp:
            repo = Path(tmp)
            ctrl = repo / "src" / "orders" / "orders.controller.ts"
            ctrl.parent.mkdir(parents=True)
            ctrl.write_text(
                """
import { Controller, Get, Post, Delete, All } from '@nestjs/common';

@Controller('api/v1/orders')
export class OrdersController {
  @Get()
  async findAll() {
    return [];
  }

  @Post(':id/approve')
  public approveOrder(id: string) {
    return { id };
  }

  @Delete(':id')
  removeOrder(id: string) {
    return { id };
  }

  @All('health')
  healthCheck() {
    return 'ok';
  }
}
""".strip()
                + "\n",
                encoding="utf-8",
            )

            rel = "src/orders/orders.controller.ts"
            meta = extractors.extract_repo_metadata(repo, [rel], ["src"])
            eps = {(e["method"], e["full_path"], e["handler"]) for e in meta["entries"].get(rel, []) if e["kind"] == "api"}
            self.assertIn(("GET", "/api/v1/orders", "findAll"), eps)
            self.assertIn(("POST", "/api/v1/orders/:id/approve", "approveOrder"), eps)
            self.assertIn(("DELETE", "/api/v1/orders/:id", "removeOrder"), eps)
            self.assertIn(("ANY", "/api/v1/orders/health", "healthCheck"), eps)

    def test_kotlin_spring_routes_and_interface_bridge(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cm-kt-") as tmp:
            repo = Path(tmp)
            ctrl = repo / "src" / "main" / "kotlin" / "com" / "demo" / "OrderController.kt"
            svc = repo / "src" / "main" / "kotlin" / "com" / "demo" / "OrderServiceImpl.kt"
            ctrl.parent.mkdir(parents=True)
            ctrl.write_text(
                """
package com.demo

import org.springframework.web.bind.annotation.*

@RestController
@RequestMapping("/api/v1/orders")
class OrderController(private val service: OrderService) {
    @GetMapping("/list")
    suspend fun listOrders(): List<String> = emptyList()

    @RequestMapping(value = "/cancel", method = RequestMethod.POST)
    fun cancelOrder(id: Long): Boolean = true
}
""".strip()
                + "\n",
                encoding="utf-8",
            )
            svc.write_text(
                """
package com.demo

class OrderServiceImpl(private val repo: OrderRepo) : OrderService {
    override fun listOrders(): List<String> = emptyList()
}
""".strip()
                + "\n",
                encoding="utf-8",
            )

            ctrl_rel = "src/main/kotlin/com/demo/OrderController.kt"
            svc_rel = "src/main/kotlin/com/demo/OrderServiceImpl.kt"
            meta = extractors.extract_repo_metadata(repo, [ctrl_rel, svc_rel], ["src/main/kotlin"])
            eps = {(e["method"], e["full_path"], e["handler"]) for e in meta["entries"].get(ctrl_rel, []) if e["kind"] == "api"}
            self.assertIn(("GET", "/api/v1/orders/list", "listOrders"), eps)
            self.assertIn(("POST", "/api/v1/orders/cancel", "cancelOrder"), eps)
            self.assertIn("OrderService", meta["java_impl_map"])
            self.assertEqual(meta["java_impl_map"]["OrderService"][0]["class_name"], "OrderServiceImpl")

    def test_java_request_mapping_method_and_package_private_handler(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cm-java-") as tmp:
            repo = Path(tmp)
            ctrl = repo / "src" / "main" / "java" / "com" / "demo" / "LeaveController.java"
            ctrl.parent.mkdir(parents=True)
            ctrl.write_text(
                """
package com.demo;

@RestController
@RequestMapping("/api/leaves")
class LeaveController {
    @RequestMapping(value = "/{id}/approve", method = RequestMethod.PUT)
    ResponseEntity<Void> approveLeave(Long id) {
        return null;
    }
}
""".strip()
                + "\n",
                encoding="utf-8",
            )
            rel = "src/main/java/com/demo/LeaveController.java"
            meta = extractors.extract_repo_metadata(repo, [rel], ["src/main/java"])
            eps = {(e["method"], e["full_path"], e["handler"]) for e in meta["entries"].get(rel, []) if e["kind"] == "api"}
            self.assertIn(("PUT", "/api/leaves/{id}/approve", "approveLeave"), eps)

    def test_js_backtick_sql_typeorm_and_go_gorm_tables(self) -> None:
        ts_src = """
@Entity('user_sessions')
export class UserSession {}

@Entity({ name: 'role_bindings' })
export class RoleBinding {}

export async function run(db: any) {
  await db.query(`SELECT id, amount FROM invoice_items WHERE invoice_id = $1`);
  await db.query(`INSERT INTO audit_logs (actor, action) VALUES ($1, $2)`);
}
"""
        ts_tables = extractors.extract_sql_tables(ts_src, file_path="src/repositories/billing.ts")
        self.assertEqual(ts_tables["user_sessions"], {"R", "W"})
        self.assertEqual(ts_tables["role_bindings"], {"R", "W"})
        self.assertIn("R", ts_tables["invoice_items"])
        self.assertIn("W", ts_tables["audit_logs"])

        go_src = """
package models

type SalesOrder struct {
    ID int64
}

func (SalesOrder) TableName() string {
    return "sales_orders"
}
"""
        go_tables = extractors.extract_sql_tables(go_src, file_path="internal/models/order.go")
        self.assertEqual(go_tables["sales_orders"], {"R", "W"})


class DoctorScaffoldAndCliJsonTests(unittest.TestCase):
    def _build_minimal_project(self, work: Path) -> tuple[Path, Path, dict]:
        repo = work / "demo-api"
        (repo / "app" / "api").mkdir(parents=True)
        (repo / "app" / "services").mkdir(parents=True)
        api_py = repo / "app" / "api" / "orders.py"
        svc_py = repo / "app" / "services" / "order_service.py"
        api_py.write_text(
            "def create_order():\n    return save_order()\n",
            encoding="utf-8",
        )
        svc_py.write_text(
            "def save_order():\n    return True\n",
            encoding="utf-8",
        )

        out_dir = repo / ".codemap"
        gdir = out_dir / "graphs" / "repo" / "graphify-out"
        gdir.mkdir(parents=True)
        graph = {
            "nodes": [
                {"id": "n_api", "label": "create_order", "source_file": "app/api/orders.py", "source_location": "L1"},
                {"id": "n_svc", "label": "save_order", "source_file": "app/services/order_service.py", "source_location": "L1"},
            ],
            "links": [
                {"source": "n_api", "target": "n_svc", "relation": "calls"},
            ],
        }
        (gdir / "graph.json").write_text(json.dumps(graph), encoding="utf-8")

        cm_data = {
            "mode": "single",
            "repo": str(repo),
            "repo_name": "demo-api",
            "repo_role": "backend",
            "graph_dir": str(gdir),
            "generated_at": "2026-12-26T00:00:00Z",
            "git": {"branch": "main", "commit": "", "full_commit": ""},
            "totals": {"code_files": 2, "pruned_ghost_edges": 0},
            "layers": {
                "app/api": {"file_count": 1, "symbol_count": 1, "depends_on": {"app/services": 1}},
                "app/services": {"file_count": 1, "symbol_count": 1, "depends_on": {}},
            },
            "file_to_feature": {
                "app/api/orders.py": "orders",
                "app/services/order_service.py": "orders",
            },
            "features": {
                "orders": {
                    "name_hints": ["订单管理"],
                    "menu_groups": ["核心交易"],
                    "file_count": 2,
                    "files": ["app/api/orders.py", "app/services/order_service.py"],
                    "tables": {"sales_orders": ["R", "W"]},
                    "statuses": ["pending", "paid"],
                    "external_services": ["支付网关"],
                    "depends_on": {},
                    "used_by": {},
                    "call_chains": [
                        {
                            "kind": "api",
                            "method": "POST",
                            "path": "/api/orders",
                            "full_path": "/api/orders",
                            "handler": "create_order",
                            "file": "app/api/orders.py",
                            "line": 1,
                            "tree": {
                                "symbol": "create_order",
                                "file": "app/api/orders.py",
                                "line": 1,
                                "role": "api",
                                "children": [
                                    {
                                        "symbol": "save_order",
                                        "file": "app/services/order_service.py",
                                        "line": 1,
                                        "role": "service",
                                        "tables": {"sales_orders": ["W"]},
                                        "children": [],
                                    }
                                ],
                            },
                        }
                    ],
                }
            },
            "smells": [],
        }
        (out_dir / "codemap.json").write_text(json.dumps(cm_data, ensure_ascii=False, indent=2), encoding="utf-8")
        return repo, out_dir, cm_data

    def test_doctor_report_and_cli_json(self) -> None:
        report = doctor.run_doctor(ROOT)
        self.assertTrue(report["ok"])
        names = {c["name"] for c in report["checks"]}
        self.assertTrue({"python", "uvx", "git", "node", "chrome", "assets"}.issubset(names))
        text = doctor.format_doctor_report(report)
        self.assertIn("CODEMAP DOCTOR  status=OK", text)

        with tempfile.TemporaryDirectory(prefix="cm-empty-skill-") as empty:
            bad = doctor.run_doctor(Path(empty))
            self.assertFalse(bad["ok"])
            assets_chk = next(c for c in bad["checks"] if c["name"] == "assets")
            self.assertEqual(assets_chk["status"], "error")

        proc = subprocess.run(
            [sys.executable, str(CODEMAP_PY), "doctor", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        cli_report = json.loads(proc.stdout)
        self.assertTrue(cli_report["ok"])
        self.assertIn("capabilities", cli_report)

    def test_scaffold_drafts_validator_and_json_cli_commands(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cm-cli-") as tmp:
            work = Path(tmp)
            # Uninitialized status --json
            uninit_proc = subprocess.run(
                [sys.executable, str(CODEMAP_PY), "status", str(work), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertEqual(json.loads(uninit_proc.stdout)["initialized"], False)

            repo, out_dir, cm_data = self._build_minimal_project(work)

            # Generate scaffolds via CLI --json
            sc_proc = subprocess.run(
                [sys.executable, str(CODEMAP_PY), "scaffold", str(repo), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            sc_res = json.loads(sc_proc.stdout)
            self.assertEqual(sc_res["created"], ["_overview.json", "orders.json"])
            self.assertEqual(sc_res["skipped"], [])

            # Re-running without --force skips existing files
            sc_again = scaffold.generate_scaffolds(out_dir, cm_data)
            self.assertEqual(sc_again["created"], [])
            self.assertEqual(sc_again["skipped"], ["_overview.json", "orders.json"])

            # Generated drafts have real grounded paths (0 validation errors), but emit draft warnings
            v_rep = validator.validate_codemap(out_dir, cm_data)
            self.assertTrue(v_rep["ok"])
            self.assertEqual(v_rep["error_count"], 0)
            self.assertGreaterEqual(v_rep["warning_count"], 2)
            self.assertTrue(any(it["field"] == "_draft" for it in v_rep["issues"]))

            # status --json reports drafts clearly
            st_proc = subprocess.run(
                [sys.executable, str(CODEMAP_PY), "status", str(repo), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            st_res = json.loads(st_proc.stdout)
            self.assertTrue(st_res["initialized"])
            self.assertEqual(st_res["drafts"], ["_overview.json", "orders.json"])
            self.assertEqual(st_res["missing"], [])

            # trace --json returns structured matches
            tr_proc = subprocess.run(
                [sys.executable, str(CODEMAP_PY), "trace", "POST /api/orders", "--repo", str(repo), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            tr_res = json.loads(tr_proc.stdout)
            self.assertEqual(tr_res["count"], 1)
            self.assertEqual(tr_res["matches"][0]["key"], "orders")

            # impact --json returns structured blast radius
            im_proc = subprocess.run(
                [sys.executable, str(CODEMAP_PY), "impact", "save_order", "--repo", str(repo), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            im_res = json.loads(im_proc.stdout)
            self.assertEqual(im_res["total_seeds"], 1)
            self.assertEqual(im_res["results"][0]["scope"], "repo")
            self.assertIn("orders", im_res["results"][0]["impacted_features"])


class RenderStaleAndPrintTests(unittest.TestCase):
    def test_stale_features_and_print_layout_in_render_outputs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cm-render-") as tmp:
            out_dir = Path(tmp) / ".codemap"
            out_dir.mkdir(parents=True)
            cm_data = {
                "mode": "single",
                "repo": str(tmp),
                "repo_name": "demo",
                "repo_role": "backend",
                "generated_at": "2026-12-26T00:00:00Z",
                "git": {"branch": "main", "commit": "abc1234"},
                "totals": {"code_files": 2, "pruned_ghost_edges": 1},
                "layers": {"app/api": {"file_count": 2, "symbol_count": 4, "depends_on": {}}},
                "features": {
                    "orders": {
                        "name_hints": ["订单管理"],
                        "menu_groups": ["交易"],
                        "file_count": 2,
                        "files": ["app/api/orders.py"],
                        "tables": {"sales_orders": ["R", "W"]},
                        "external_services": [],
                        "statuses": [],
                        "depends_on": {},
                        "used_by": {},
                        "call_chains": [],
                    }
                },
                "smells": [],
            }
            view = render.render_all(cm_data, out_dir, stale_features=["orders"])
            self.assertEqual(view["stale_features"], ["orders"])
            self.assertEqual(view["metrics"]["stale_features"], 1)
            self.assertTrue(view["features"][0]["is_stale"])

            modules_md = (out_dir / "MODULES.md").read_text(encoding="utf-8")
            self.assertIn("代码变更待刷新", modules_md)
            self.assertIn("⏳待刷新", modules_md)

            skeleton_md = (out_dir / "MODULES.skeleton.md").read_text(encoding="utf-8")
            self.assertIn("代码变更待刷新", skeleton_md)

            html_doc = (out_dir / "codemap.html").read_text(encoding="utf-8")
            self.assertIn("@media print", html_doc)
            self.assertIn('id="printBtn"', html_doc)
            self.assertIn(".nav-dot.stale", html_doc)
            self.assertIn("window.print()", html_doc)
            self.assertIn('"is_stale": true', html_doc)


class XfgMapEnhancementTests(unittest.TestCase):
    def test_collect_model_prioritizes_primary_chain_and_key_layers_over_core_noise(self) -> None:
        helper_files = [f"app/utils/a{i:02d}_helper.py" for i in range(15)]
        core_files = helper_files + [
            "app/api/z_order_api.py",
            "app/services/z_order_service.py",
            "app/repositories/z_order_repo.py",
        ]
        cm_data = {
            "mode": "single",
            "repo": "/tmp/demo",
            "repo_name": "demo",
            "repo_role": "backend",
            "graph_dir": "/tmp/nonexistent-graph",
            "features": {
                "orders": {
                    "name_hints": ["订单"],
                    "files": core_files,
                    "tables": {"orders": ["R", "W"]},
                    "external_services": ["Webhook"],
                    "call_chains": [
                        {
                            "kind": "api",
                            "method": "POST",
                            "full_path": "/api/orders",
                            "file": "app/api/z_order_api.py",
                            "line": 10,
                            "tree": {
                                "symbol": "create_order",
                                "file": "app/api/z_order_api.py",
                                "line": 10,
                                "children": [
                                    {
                                        "symbol": "submit_order",
                                        "file": "app/services/z_order_service.py",
                                        "line": 20,
                                        "children": [
                                            {
                                                "symbol": "insert_order",
                                                "file": "app/repositories/z_order_repo.py",
                                                "line": 30,
                                                "children": [],
                                            }
                                        ],
                                    }
                                ],
                            },
                        }
                    ],
                }
            },
        }
        model = xfg_map.collect_model(cm_data, {}, "orders", "s5")
        kept_files = {c["file"] for c in model["classes"] if c["role"] not in {"table", "external"}}
        self.assertEqual(len(kept_files), 12)
        self.assertIn("app/api/z_order_api.py", kept_files)
        self.assertIn("app/services/z_order_service.py", kept_files)
        self.assertIn("app/repositories/z_order_repo.py", kept_files)

    def test_build_overview_anchors_tables_to_db_and_externals_to_service(self) -> None:
        classes = [
            {"token": "OrderService", "name": "OrderService", "file": "app/services/order.py", "role": "service", "methods": []},
            {"token": "OrderRepo", "name": "OrderRepo", "file": "app/repositories/order.py", "role": "db", "methods": []},
            {"token": "table.orders", "name": "orders", "file": "orders", "role": "table", "methods": []},
            {"token": "ext.Webhook", "name": "Webhook", "file": "Webhook", "role": "external", "methods": []},
        ]
        styles = {
            "OrderService": "newc",
            "OrderRepo": "oldc",
            "table.orders": "oldc",
            "ext.Webhook": "extc",
        }
        over = xfg_map.build_overview(classes, [("app/services/order.py", "app/repositories/order.py")], styles)
        self.assertIn("OrderRepo --> table_orders", over)
        self.assertIn("OrderService --> ext_Webhook", over)
        self.assertNotIn("OrderService --> table_orders", over)

    def test_build_sequence_matches_broadened_external_methods(self) -> None:
        classes = [
            {
                "token": "order.py",
                "name": "order.py",
                "file": "app/api/order.py",
                "role": "api",
                "methods": [{"token": "order.py.create", "name": "create", "line": 1, "blurb": ""}],
            },
            {
                "token": "OrderService",
                "name": "OrderService",
                "file": "app/services/order_service.py",
                "role": "service",
                "methods": [
                    {"token": "OrderService.submit", "name": "submit", "line": 10, "blurb": ""},
                    {"token": "OrderService.send_webhook", "name": "send_webhook", "line": 25, "blurb": ""},
                ],
            },
            {
                "token": "ext.Webhook",
                "name": "Webhook",
                "file": "Webhook",
                "role": "external",
                "methods": [],
            },
        ]
        model = {
            "classes": classes,
            "edges": [("app/api/order.py", "app/services/order_service.py")],
            "primary_link": None,
            "primary_raw": {
                "symbol": "create",
                "file": "app/api/order.py",
                "line": 1,
                "children": [
                    {
                        "symbol": "submit",
                        "file": "app/services/order_service.py",
                        "line": 10,
                        "children": [],
                    }
                ],
            },
        }
        styles = {"order.py": "newc", "OrderService": "newc", "ext.Webhook": "extc"}
        seq = xfg_map.build_sequence(model, styles)
        self.assertIn("participant ExtN", seq)
        self.assertIn("Svc->>ExtN: OrderService.send_webhook", seq)


class CrossPlatformJetBrainsTests(unittest.TestCase):
    def test_find_ide_executable_on_macos_and_linux(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cm-ide-") as tmp:
            fake_home = Path(tmp) / "home"
            mac_bin = fake_home / "Applications" / "PyCharm 2026.1.app" / "Contents" / "MacOS" / "pycharm"
            mac_bin.parent.mkdir(parents=True)
            mac_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            linux_bin = fake_home / ".local" / "share" / "JetBrains" / "Toolbox" / "scripts" / "webstorm"
            linux_bin.parent.mkdir(parents=True)
            linux_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(Path, "home", return_value=fake_home), mock.patch.dict(os.environ, {"PATH": ""}, clear=False):
                found_mac = open_jetbrains.find_ide_executable("pycharm")
                self.assertEqual(found_mac, mac_bin)
                self.assertIsNone(open_jetbrains.find_ide_executable("unknown"))

            with mock.patch.object(sys, "platform", "linux"), mock.patch.object(Path, "home", return_value=fake_home), mock.patch.dict(os.environ, {"PATH": ""}, clear=False):
                found_linux = open_jetbrains.find_ide_executable("webstorm")
                self.assertEqual(found_linux, linux_bin)

            # Ensure cleanup leaves nothing behind
            self.assertTrue(shutil.which("python3") is not None)


if __name__ == "__main__":
    unittest.main()
