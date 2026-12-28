"""Regression tests for residual analysis/viewer gaps on v1.3.0.

Covers nested FastAPI include_router prefixes, AnnAssign routers, MyBatis
--exclude scanning, query_impact ghost-edge alignment, sibling pairing,
third frontend feature keys, and offline viewer jump/encoding/storage.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
VIEWER = ROOT / "templates" / "viewer_template.html"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import callgraph  # noqa: E402
import extractors  # noqa: E402


def _write(base: Path, rel: str, content: str) -> Path:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")
    return path


def _api_paths(meta: dict, rel: str) -> set[tuple[str, str]]:
    return {
        (e["method"], e["full_path"])
        for e in meta["entries"].get(rel, [])
        if e.get("kind") == "api"
    }


class NestedIncludeRouterTests(unittest.TestCase):
    def test_nested_include_router_composes_parent_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _write(
                repo,
                "app/main.py",
                """
                from fastapi import FastAPI
                from app.api import api

                app = FastAPI()
                app.include_router(api)
                """,
            )
            _write(
                repo,
                "app/api.py",
                """
                from fastapi import APIRouter
                from app.routes import users

                api = APIRouter(prefix="/api")
                api.include_router(users.router, prefix="/v3")
                """,
            )
            _write(
                repo,
                "app/routes/users.py",
                """
                from fastapi import APIRouter

                router = APIRouter()

                @router.get("/users/{user_id}")
                def get_user(user_id: int):
                    return user_id
                """,
            )
            files = ["app/main.py", "app/api.py", "app/routes/users.py"]
            meta = extractors.extract_repo_metadata(repo, files, ["app"])
            paths = _api_paths(meta, "app/routes/users.py")
            self.assertIn(("GET", "/api/v3/users/{user_id}"), paths)
            self.assertNotIn(("GET", "/v3/users/{user_id}"), paths)


class AnnAssignRouterTests(unittest.TestCase):
    def test_annassign_router_prefix_and_health_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _write(
                repo,
                "app/main.py",
                """
                from fastapi import FastAPI, APIRouter

                app = FastAPI()
                router: APIRouter = APIRouter(prefix="/items")

                @router.get("/{item_id}")
                def get_item(item_id: int):
                    return item_id

                @app.get("/health")
                def health():
                    return {"ok": True}
                """,
            )
            meta = extractors.extract_repo_metadata(repo, ["app/main.py"], ["app"])
            paths = _api_paths(meta, "app/main.py")
            self.assertIn(("GET", "/items/{item_id}"), paths)
            self.assertIn(("GET", "/health"), paths)
            self.assertNotIn(("GET", "/items/health"), paths)


class MyBatisExcludeTests(unittest.TestCase):
    def test_mybatis_scan_honors_exclude_and_skips_dir_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            mapper_xml = """
                <?xml version="1.0" encoding="UTF-8"?>
                <mapper namespace="com.demo.UserMapper">
                  <select id="find">SELECT id FROM users</select>
                </mapper>
            """
            hidden_xml = """
                <?xml version="1.0" encoding="UTF-8"?>
                <mapper namespace="com.demo.HiddenMapper">
                  <select id="find">SELECT id FROM secrets</select>
                </mapper>
            """
            _write(repo, "src/main/resources/mapper/UserMapper.xml", mapper_xml)
            _write(repo, "secret/HiddenMapper.xml", hidden_xml)
            link_dir = repo / "linked-mappers"
            try:
                os.symlink(repo / "secret", link_dir, target_is_directory=True)
            except OSError:
                self.skipTest("directory symlinks are not supported")

            meta = extractors.extract_repo_metadata(
                repo,
                [],
                [],
                excludes=["secret/**"],
            )
            methods = meta["xml_tables_by_method"]
            self.assertIn("UserMapper::find", methods)
            self.assertNotIn("HiddenMapper::find", methods)

            unfiltered = extractors.extract_repo_metadata(repo, [], [])
            self.assertIn("HiddenMapper::find", unfiltered["xml_tables_by_method"])
            # Directory symlink must not be followed even without --exclude.
            linked_hits = [
                key
                for key in unfiltered["xml_tables_by_method"]
                if key.startswith("HiddenMapper::")
            ]
            self.assertEqual(linked_hits, ["HiddenMapper::find"])


class QueryImpactAlignmentTests(unittest.TestCase):
    def test_impact_prunes_cross_dir_extracted_and_dot_get(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            gdir = repo / "graph"
            gdir.mkdir()
            _write(repo, "svc/worker.py", "def persist_order():\n    return 1\n")
            _write(repo, "web/page.py", "def render():\n    persist_order()\n")
            _write(repo, "store/cache.py", "def get():\n    return 1\n")
            _write(repo, "api/handler.py", "def load():\n    cache.get()\n")
            graph = {
                "nodes": [
                    {"id": "persist", "label": "persist_order()", "source_file": "svc/worker.py"},
                    {"id": "render", "label": "render()", "source_file": "web/page.py"},
                    {"id": "get", "label": ".get()", "source_file": "store/cache.py"},
                    {"id": "load", "label": "load()", "source_file": "api/handler.py"},
                ],
                "links": [
                    {
                        "source": "render",
                        "target": "persist",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                    },
                    {
                        "source": "load",
                        "target": "get",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                    },
                ],
            }
            (gdir / "graph.json").write_text(json.dumps(graph), encoding="utf-8")
            analysis = callgraph.analyze_single_repo(repo, gdir, excludes=[])
            self.assertGreaterEqual(analysis["totals"]["pruned_ghost_edges"], 2)

            cm = {
                "mode": "single",
                "repo": str(repo),
                "graph_dir": str(gdir),
                "file_to_feature": {
                    "svc/worker.py": "orders",
                    "web/page.py": "web",
                    "store/cache.py": "cache",
                    "api/handler.py": "api",
                },
                "features": {
                    "orders": {"files": ["svc/worker.py"], "tables": {}, "call_chains": []},
                    "web": {"files": ["web/page.py"], "tables": {}, "call_chains": []},
                    "cache": {"files": ["store/cache.py"], "tables": {}, "call_chains": []},
                    "api": {"files": ["api/handler.py"], "tables": {}, "call_chains": []},
                },
            }
            persist_imp = callgraph.query_impact(gdir, "persist_order", cm, depth=3)
            persist_callers = {s["symbol"] for s in persist_imp["impacted_symbols"]}
            self.assertNotIn("render", persist_callers)

            get_imp = callgraph.query_impact(gdir, "get", cm, depth=3)
            get_callers = {s["symbol"] for s in get_imp["impacted_symbols"]}
            self.assertNotIn("load", get_callers)

    def test_impact_includes_depends_and_implements_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            gdir = repo / "graph"
            gdir.mkdir()
            _write(
                repo,
                "app/api.py",
                """
                from fastapi import APIRouter, Depends

                router = APIRouter()

                def get_current_user():
                    return {"id": 1}

                @router.get("/users")
                def list_users(user=Depends(get_current_user)):
                    return user
                """,
            )
            graph = {
                "nodes": [
                    {"id": "dep", "label": "get_current_user()", "source_file": "app/api.py"},
                    {"id": "handler", "label": "list_users()", "source_file": "app/api.py"},
                ],
                "links": [],
            }
            (gdir / "graph.json").write_text(json.dumps(graph), encoding="utf-8")
            cm = {
                "mode": "single",
                "repo": str(repo),
                "graph_dir": str(gdir),
                "excludes": [],
                "file_to_feature": {"app/api.py": "users"},
                "features": {
                    "users": {
                        "files": ["app/api.py"],
                        "tables": {},
                        "call_chains": [
                            {
                                "kind": "api",
                                "method": "GET",
                                "path": "/users",
                                "full_path": "/users",
                                "handler": "list_users",
                                "file": "app/api.py",
                                "line": 9,
                            }
                        ],
                    }
                },
            }
            dep_imp = callgraph.query_impact(gdir, "get_current_user", cm, depth=3)
            dep_syms = {(s["symbol"], s["relation"]) for s in dep_imp["impacted_symbols"]}
            self.assertIn(("list_users", "depends"), dep_syms)
            self.assertTrue(any(a["handler"] == "list_users" for a in dep_imp["impacted_apis"]))

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            gdir = repo / "graph"
            gdir.mkdir()
            _write(
                repo,
                "src/main/java/com/demo/UserService.java",
                """
                package com.demo;
                public interface UserService {
                    String findUser();
                }
                """,
            )
            _write(
                repo,
                "src/main/java/com/demo/UserServiceImpl.java",
                """
                package com.demo;
                public class UserServiceImpl implements UserService {
                    public String findUser() { return "u"; }
                }
                """,
            )
            _write(
                repo,
                "src/main/java/com/demo/UserController.java",
                """
                package com.demo;
                public class UserController {
                    public String show(UserService svc) { return svc.findUser(); }
                }
                """,
            )
            graph = {
                "nodes": [
                    {
                        "id": "iface",
                        "label": "findUser()",
                        "source_file": "src/main/java/com/demo/UserService.java",
                    },
                    {
                        "id": "impl",
                        "label": "findUser()",
                        "source_file": "src/main/java/com/demo/UserServiceImpl.java",
                    },
                    {
                        "id": "ctrl",
                        "label": "show()",
                        "source_file": "src/main/java/com/demo/UserController.java",
                    },
                ],
                "links": [
                    {
                        "source": "ctrl",
                        "target": "iface",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                    }
                ],
            }
            (gdir / "graph.json").write_text(json.dumps(graph), encoding="utf-8")
            cm = {
                "mode": "single",
                "repo": str(repo),
                "graph_dir": str(gdir),
                "excludes": [],
                "file_to_feature": {
                    "src/main/java/com/demo/UserService.java": "users",
                    "src/main/java/com/demo/UserServiceImpl.java": "users",
                    "src/main/java/com/demo/UserController.java": "users",
                },
                "features": {
                    "users": {
                        "files": ["src/main/java/com/demo/UserController.java"],
                        "tables": {},
                        "call_chains": [],
                    }
                },
            }
            impl_imp = callgraph.query_impact(gdir, "UserServiceImpl::findUser", cm, depth=4)
            impl_rels = {s["relation"] for s in impl_imp["impacted_symbols"]}
            impl_syms = {s["symbol"] for s in impl_imp["impacted_symbols"]}
            self.assertIn("implements_bridge", impl_rels)
            self.assertIn("show", impl_syms)


class SiblingPairingTests(unittest.TestCase):
    def test_same_stem_beats_unrelated_web_and_order_is_sorted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            api = root / "proj-a-api"
            same = root / "proj-a-web"
            other = root / "proj-b-web"
            aaa = root / "aaa-web"
            for d in (api, same, other, aaa):
                d.mkdir()
            (api / "pyproject.toml").write_text("[project]\nname='proj-a-api'\n", encoding="utf-8")
            for fe in (same, other, aaa):
                (fe / "package.json").write_text('{"dependencies":{"vue":"^3.0.0"}}', encoding="utf-8")
            det_fe, det_be = callgraph.detect_sibling_pair(api)
            self.assertEqual(det_fe, same.resolve())
            self.assertEqual(det_be, api.resolve())


class ThirdFrontendFeatureKeyTests(unittest.TestCase):
    def test_third_frontend_feature_gets_fe2_key(self) -> None:
        def feat(name: str, file: str) -> dict:
            return {
                "files": [file],
                "name_hints": [name],
                "menu_groups": [],
                "call_chains": [],
                "entries": [
                    {
                        "kind": "call",
                        "method": "GET",
                        "path": "/orders",
                        "handler": name,
                        "file": file,
                        "line": 1,
                    }
                ],
            }

        fe_data = {
            "repo": "/tmp/fe",
            "repo_name": "demo-web",
            "git": {"branch": "main", "commit": "abc", "dirty": ""},
            "features": {
                "orders": feat("orders", "src/api/orders.ts"),
                "orders_admin": feat("ordersAdmin", "src/api/ordersAdmin.ts"),
                "orders_mobile": feat("ordersMobile", "src/api/ordersMobile.ts"),
            },
            "other_modules": {},
            "totals": {"code_files": 3, "nodes": 3, "pruned_ghost_edges": 0},
            "layers": {},
            "smells": [],
        }
        be_data = {
            "repo": "/tmp/be",
            "repo_name": "demo-api",
            "git": {"branch": "main", "commit": "def", "dirty": ""},
            "features": {
                "orders": {
                    "files": ["app/orders.py"],
                    "name_hints": ["Orders"],
                    "tables": {},
                    "statuses": [],
                    "external_services": [],
                    "call_chains": [
                        {
                            "kind": "api",
                            "method": "GET",
                            "path": "/orders",
                            "full_path": "/orders",
                            "norm_path": "/orders",
                            "handler": "list_orders",
                            "file": "app/orders.py",
                            "line": 1,
                        }
                    ],
                }
            },
            "other_modules": {},
            "totals": {"code_files": 1, "nodes": 1, "pruned_ghost_edges": 0},
            "layers": {},
            "smells": [],
        }
        fs = callgraph.link_fullstack_repos(fe_data, be_data)
        keys = set(fs["unified_features"])
        self.assertIn("orders", keys)
        self.assertIn("orders_fe", keys)
        self.assertIn("orders_fe2", keys)
        self.assertEqual(fs["unified_features"]["orders_fe"]["fe_key"] in {"orders_admin", "orders_mobile", "orders"}, True)
        fe_keys = {fs["unified_features"][k]["fe_key"] for k in ("orders", "orders_fe", "orders_fe2")}
        self.assertEqual(fe_keys, {"orders", "orders_admin", "orders_mobile"})


class ViewerJumpAndStorageTests(unittest.TestCase):
    def test_viewer_abspath_encoding_and_localstorage_securityerror(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is required for viewer behavior checks")
        html = VIEWER.read_text(encoding="utf-8")
        self.assertIn("function absPath(", html)
        self.assertIn("function encodeFilePath(", html)
        self.assertIn("function storageGet(", html)

        harness = r"""
const fs = require("fs");
const vm = require("vm");
const html = fs.readFileSync(process.argv[2], "utf8");
const scripts = [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/gi)].map(m => m[1]);
let app = scripts.find(s => s.includes("function absPath(") && !s.includes("__CODEMAP_JSON__"));
if (!app) { console.error("viewer script missing"); process.exit(2); }
app = app.replace("window.__CODEMAP_DATA__ = __CODEMAP_JSON__;", "");
if (!app.includes("})();")) { console.error("viewer IIFE close missing"); process.exit(2); }
app = app.replace(/\}\)\(\);\s*$/, "window.__TEST__ = { absPath, encodeFilePath, ideHref, state };\n})();");

function makeEl(id) {
  return {
    id,
    hidden: false,
    value: "",
    innerHTML: "",
    textContent: "",
    className: "",
    dataset: {},
    options: [{ text: "Cursor" }],
    selectedIndex: 0,
    style: {},
    classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } },
    addEventListener() {},
    setAttribute() {},
    getAttribute() { return null; },
    querySelector() { return makeEl(id + "-q"); },
    querySelectorAll() { return []; },
    focus() {},
    select() {},
    click() {},
  };
}
const elements = new Map();
function getEl(id) {
  if (!elements.has(id)) elements.set(id, makeEl(id));
  return elements.get(id);
}
const document = {
  body: makeEl("body"),
  documentElement: makeEl("html"),
  getElementById: (id) => getEl(id),
  querySelector: () => makeEl("q"),
  querySelectorAll: () => [],
  createElement: () => makeEl("created"),
  addEventListener() {},
};
const location = { hash: "", href: "file:///tmp/codemap.html" };
const windowObj = {
  __CODEMAP_DATA__: {
    title: "demo",
    mode: "fullstack",
    primary_repo: "/repos/demo-api",
    be_repo: "/repos/demo-api",
    fe_repo: "/repos/demo-web",
    default_ide: "cursor",
    features: [],
  },
  addEventListener() {},
  location,
};
const localStorage = {
  getItem() { const err = new Error("blocked"); err.name = "SecurityError"; throw err; },
  setItem() { const err = new Error("blocked"); err.name = "SecurityError"; throw err; },
};
const sandbox = {
  window: windowObj,
  document,
  location,
  localStorage,
  navigator: {},
  console,
  setTimeout,
  clearTimeout,
  URLSearchParams,
  encodeURI,
  encodeURIComponent,
};
sandbox.window.document = document;
vm.createContext(sandbox);
let threw = null;
try {
  vm.runInContext(app, sandbox);
} catch (err) {
  threw = String(err && err.stack ? err.stack : err);
}
const api = sandbox.window.__TEST__;
if (!api) {
  console.log(JSON.stringify({ threw: threw || "viewer helpers not exported", be: "", encoded: "", vscode: "" }));
  process.exit(threw ? 1 : 2);
}
api.state.ide = "cursor";
const be = api.absPath("src/main/java/com/Example.java", "be");
const encoded = api.ideHref("docs/请假 说明#1?.md", 3, "be");
api.state.ide = "vscode";
const vscode = api.ideHref("docs/请假 说明#1?.md", 3, "be");
console.log(JSON.stringify({ threw, be, encoded, vscode }));
"""
        with tempfile.TemporaryDirectory() as td:
            js_path = Path(td) / "viewer_check.js"
            js_path.write_text(harness, encoding="utf-8")
            proc = subprocess.run(
                [node, str(js_path), str(VIEWER)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertIsNone(payload["threw"], payload)
        self.assertEqual(payload["be"], "/repos/demo-api/src/main/java/com/Example.java")
        self.assertIn("cursor://file/", payload["encoded"])
        self.assertIn("%20", payload["encoded"])
        self.assertIn("%23", payload["encoded"])
        self.assertIn("%3F", payload["encoded"])
        self.assertTrue("%E8%AF%B7" in payload["encoded"] or "请假" not in payload["encoded"])
        self.assertIn("vscode://file/", payload["vscode"])
        self.assertIn("%20", payload["vscode"])
        self.assertNotIn("请假", payload["vscode"])


if __name__ == "__main__":
    unittest.main()
