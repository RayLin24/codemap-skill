"""Stdlib regression tests for route extraction, impact, pairing, and the viewer.

Run without uvx:

    python -m unittest discover -s tests -p 'test_*.py'
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import callgraph  # noqa: E402
import extractors  # noqa: E402

TOY = ROOT / "examples" / "toy-fullstack"
TEMPLATE = ROOT / "templates" / "viewer_template.html"


def _rel_files(repo: Path) -> list[str]:
    files: list[str] = []
    for path in repo.rglob("*"):
        if path.is_file() and not path.is_symlink():
            files.append(path.relative_to(repo).as_posix())
    return sorted(files)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _feature(**extra: object) -> dict:
    base = {
        "name_hints": [],
        "menu_groups": [],
        "call_chains": [],
        "entries": [],
        "files": [],
        "tables": {},
        "external_services": [],
        "statuses": [],
        "depends_on": {},
        "used_by": {},
    }
    base.update(extra)
    return base


def _api_chain(method: str, path: str, handler: str = "handle", file: str = "app.py", line: int = 1) -> dict:
    return {
        "kind": "api",
        "method": method,
        "path": path,
        "full_path": path,
        "norm_path": callgraph.normalize_url_template(path),
        "handler": handler,
        "file": file,
        "line": line,
        "tree": None,
        "tables": {},
        "externals": [],
    }


def _link(be_features: dict, fe_features: dict) -> dict:
    return callgraph.link_fullstack_repos(
        {"features": fe_features, "other_modules": {}},
        {"features": be_features, "other_modules": {}},
    )


def _js_function(src: str, name: str) -> str:
    marker = f"function {name}"
    start = src.find(marker)
    if start < 0:
        raise AssertionError(f"missing function {name}")
    open_brace = src.find("{", start)
    if open_brace < 0:
        raise AssertionError(f"missing body for {name}")
    i = open_brace
    depth = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch in "\"'`":
            quote = ch
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            i = src.find("\n", i)
            if i < 0:
                break
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start : i + 1]
        i += 1
    raise AssertionError(f"unbalanced function {name}")


def _node(source: str) -> dict:
    proc = subprocess.run(
        ["node", "-e", source],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed\n{proc.stderr}\nSOURCE:\n{source}")
    return json.loads(proc.stdout)


class ExtractorTests(unittest.TestCase):
    def test_relative_route_imports_are_normalized(self) -> None:
        self.assertEqual(
            extractors.normalize_frontend_import("../views/leaves/LeavePage.vue", "src/router/index.ts", "src"),
            "src/views/leaves/LeavePage.vue",
        )
        self.assertEqual(
            extractors.normalize_frontend_import("./Child.vue", "src/router/index.ts", "src"),
            "src/router/Child.vue",
        )
        pages = extractors.parse_frontend_routes(
            (TOY / "leave-demo-web" / "src" / "router" / "index.ts").read_text(encoding="utf-8"),
            "src/router/index.ts",
            "src",
        )
        self.assertEqual(pages[0]["file"], "src/views/leaves/LeavePage.vue")
        self.assertEqual(pages[0]["path"], "/hr/leaves")

    def test_toy_frontend_page_lands_on_real_file(self) -> None:
        repo = TOY / "leave-demo-web"
        meta = extractors.extract_repo_metadata(repo, _rel_files(repo), ["src"])
        self.assertIn("src/views/leaves/LeavePage.vue", meta["entries"])
        self.assertNotIn("src/router/../views/leaves/LeavePage.vue", meta["entries"])
        page = meta["entries"]["src/views/leaves/LeavePage.vue"][0]
        self.assertEqual(page["kind"], "page")
        self.assertEqual(page["path"], "/hr/leaves")
        self.assertEqual(page["title"], "请假申请")

    def test_toy_include_router_prefix_is_applied(self) -> None:
        repo = TOY / "leave-demo-api"
        meta = extractors.extract_repo_metadata(repo, _rel_files(repo), ["app"])
        paths = sorted(
            entry["full_path"]
            for entries in meta["entries"].values()
            for entry in entries
            if entry["kind"] == "api"
        )
        self.assertEqual(
            paths,
            [
                "/api/v1/leaves",
                "/api/v1/leaves/{leave_id}",
                "/api/v1/leaves/{leave_id}/approve",
            ],
        )
        self.assertNotIn("/leaves/{leave_id}/approve", paths)

    def test_nested_include_router_prefixes_compose(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(
                repo / "app" / "routers" / "users.py",
                "from fastapi import APIRouter\n"
                "router = APIRouter(prefix='/users')\n"
                "@router.get('/{user_id}')\n"
                "def get_user(user_id: int):\n"
                "    return {}\n",
            )
            _write(
                repo / "app" / "api.py",
                "from fastapi import APIRouter\n"
                "from app.routers.users import router as users_router\n"
                "api = APIRouter(prefix='/api')\n"
                "api.include_router(users_router, prefix='/v3')\n",
            )
            _write(
                repo / "app" / "main.py",
                "from fastapi import FastAPI\n"
                "from app.api import api\n"
                "app = FastAPI()\n"
                "app.include_router(api)\n",
            )
            _write(repo / "app" / "__init__.py", "")
            _write(repo / "app" / "routers" / "__init__.py", "")
            meta = extractors.extract_repo_metadata(repo, _rel_files(repo), ["app"])
            paths = [
                entry["full_path"]
                for entries in meta["entries"].values()
                for entry in entries
                if entry["kind"] == "api"
            ]
            self.assertEqual(paths, ["/api/v3/users/{user_id}"])

    def test_annassign_router_and_health_route_stay_isolated(self) -> None:
        text = (
            "from fastapi import APIRouter, FastAPI\n"
            "router: APIRouter = APIRouter(prefix='/items', tags=['items'])\n"
            "STATUS_OK: str = 'ok'\n"
            "class OrderStatus:\n"
            "    DRAFT: str = 'draft'\n"
            "@router.post('/new')\n"
            "def create_item():\n"
            "    return {}\n"
            "app = FastAPI()\n"
            "@app.get('/health')\n"
            "def health():\n"
            "    return {'ok': True}\n"
        )
        entries, _deps, statuses = extractors._extract_python_ast_routes(text, "app/main.py", "")
        paths = {entry["path"] for entry in entries}
        self.assertIn("/items/new", paths)
        self.assertIn("/health", paths)
        self.assertNotIn("/items/health", paths)
        self.assertIn("ok", statuses)
        self.assertIn("draft", statuses)

    def test_mybatis_scan_honors_excludes_and_skips_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            outside = root / "outside"
            _write(
                repo / "src" / "main" / "resources" / "mapper" / "UserMapper.xml",
                '<mapper namespace="com.example.UserMapper">'
                '<select id="find">select id from leave_requests where id = 1</select>'
                "</mapper>",
            )
            _write(
                repo / "secret" / "mapper" / "HiddenMapper.xml",
                '<mapper namespace="com.example.HiddenMapper">'
                '<select id="find">select id from hidden_rows where id = 1</select>'
                "</mapper>",
            )
            _write(
                outside / "mapper" / "OutsideMapper.xml",
                '<mapper namespace="com.example.OutsideMapper">'
                '<select id="find">select id from outside_rows where id = 1</select>'
                "</mapper>",
            )
            (repo / "src" / "linked").symlink_to(outside, target_is_directory=True)
            (repo / "loop").symlink_to(repo, target_is_directory=True)
            meta = extractors.extract_repo_metadata(
                repo,
                [],
                [""],
                excludes=["secret/**"],
            )
            keys = set(meta["xml_tables_by_method"])
            self.assertIn("UserMapper::find", keys)
            self.assertNotIn("HiddenMapper::find", keys)
            self.assertNotIn("OutsideMapper::find", keys)

    def test_exclude_globs(self) -> None:
        patterns = ["secret/**", "**/vendor/**", "**/*.spec.*", "dist/**"]
        self.assertTrue(extractors.path_is_excluded("secret/mapper/Hidden.xml", patterns))
        self.assertTrue(extractors.path_is_excluded("pkg/vendor/lib.xml", patterns))
        self.assertTrue(extractors.path_is_excluded("src/foo.spec.ts", patterns))
        self.assertTrue(extractors.directory_is_excluded("dist/assets", patterns))
        self.assertFalse(extractors.path_is_excluded("src/main/resources/mapper/UserMapper.xml", patterns))
        self.assertFalse(extractors.directory_is_excluded("src/main", patterns))


class CallgraphTests(unittest.TestCase):
    def test_kotlin_layer_name_is_not_prefixed_twice(self) -> None:
        root = "mod/src/main/kotlin"
        path = "mod/src/main/kotlin/com/acme/demo/controller/Foo.kt"
        layer, _segs = callgraph.layer_of(path, root)
        self.assertEqual(layer, "mod/controller")
        self.assertEqual(callgraph.file_layer_name(root, layer), "mod/controller")
        java_root = "mod/src/main/java"
        self.assertEqual(callgraph.file_layer_name(java_root, "mod/controller"), "mod/controller")
        self.assertEqual(callgraph.file_layer_name("src", "views"), "src/views")

    def test_same_package_exemption_includes_kotlin_and_dotted_names(self) -> None:
        empty: dict[str, set[str]] = {}
        self.assertFalse(
            callgraph.is_ghost_cross_file_call(
                "calls", "a/Foo.kt", "a/Bar.kt", "run", "INFERRED", empty
            )
        )
        self.assertFalse(
            callgraph.is_ghost_cross_file_call(
                "calls", "a/Foo.java", "a/Bar.java", "run", "INFERRED", empty
            )
        )
        self.assertTrue(
            callgraph.is_ghost_cross_file_call(
                "calls", "a/Foo.java", "b/Bar.java", "run", "INFERRED", empty
            )
        )
        self.assertTrue(
            callgraph.is_ghost_cross_file_call(
                "calls", "pkg/a.py", "pkg/b.py", ".get", "EXTRACTED", empty
            )
        )
        self.assertTrue(
            callgraph.is_ghost_cross_file_call(
                "calls", "pkg/a.py", "other/b.py", "approve_leave", "EXTRACTED", empty
            )
        )
        self.assertFalse(
            callgraph.is_ghost_cross_file_call(
                "calls", "pkg/a.py", "pkg/b.py", "approve_leave", "EXTRACTED", empty
            )
        )

    def test_sibling_pair_prefers_same_stem_and_node_backends(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            api = parent / "proj-a-api"
            web = parent / "proj-a-web"
            other = parent / "proj-b-web"
            for directory in (api, web, other):
                directory.mkdir()
            (web / "package.json").write_text("{}", encoding="utf-8")
            (other / "package.json").write_text("{}", encoding="utf-8")
            (api / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")
            fe, be = callgraph.detect_sibling_pair(api)
            self.assertEqual(fe, web.resolve())
            self.assertEqual(be, api.resolve())

            node_api = parent / "shop-api"
            node_web = parent / "shop-web"
            node_api.mkdir()
            node_web.mkdir()
            (node_api / "package.json").write_text('{"name":"shop-api"}', encoding="utf-8")
            (node_web / "package.json").write_text('{"name":"shop-web"}', encoding="utf-8")
            fe, be = callgraph.detect_sibling_pair(node_api)
            self.assertEqual(fe, node_web.resolve())
            self.assertEqual(be, node_api.resolve())

            lone_api = parent / "only-api"
            lone_api.mkdir()
            (lone_api / "package.json").write_text("{}", encoding="utf-8")
            fe, be = callgraph.detect_sibling_pair(lone_api)
            self.assertIsNone(fe)
            self.assertIsNone(be)

            workspace = parent / "workspace"
            (workspace / "leave-demo-api").mkdir(parents=True)
            (workspace / "leave-demo-web").mkdir()
            (workspace / "leave-demo-web" / "package.json").write_text("{}", encoding="utf-8")
            (workspace / "leave-demo-api" / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
            fe, be = callgraph.detect_sibling_pair(workspace)
            self.assertEqual(fe.name, "leave-demo-web")
            self.assertEqual(be.name, "leave-demo-api")

        fe, be = callgraph.detect_sibling_pair(TOY / "leave-demo-api")
        self.assertEqual(fe, (TOY / "leave-demo-web").resolve())
        self.assertEqual(be, (TOY / "leave-demo-api").resolve())
        fe, be = callgraph.detect_sibling_pair(TOY)
        self.assertEqual(fe.name, "leave-demo-web")
        self.assertEqual(be.name, "leave-demo-api")

    def test_http_fallback_and_real_prefix_pairing(self) -> None:
        admin = "/admin/v3/orders/{order_id}"
        self.assertEqual(callgraph.normalize_url_template(admin), "/admin/v3/orders/{param}")
        self.assertFalse(callgraph.normalize_url_template(admin).startswith("/orders"))

        be = {
            "orders": _feature(
                call_chains=[_api_chain("GET", admin, handler="get_order")],
                files=["app/orders.py"],
            )
        }
        fe_delete = {
            "orders_ui": _feature(
                entries=[
                    {
                        "kind": "call",
                        "method": "DELETE",
                        "path": "/admin/v3/orders/${id}",
                        "file": "src/api/orders.ts",
                        "line": 4,
                        "handler": "removeOrder",
                    }
                ]
            )
        }
        missed = _link(be, fe_delete)
        self.assertEqual(missed["matched_route_count"], 0)

        fe_open = {
            "orders_ui": _feature(
                entries=[
                    {
                        "kind": "call",
                        "method": "",
                        "path": "/admin/v3/orders/${id}",
                        "file": "src/api/orders.ts",
                        "line": 8,
                        "handler": "loadOrder",
                    }
                ]
            )
        }
        matched = _link(be, fe_open)
        self.assertEqual(matched["matched_route_count"], 1)
        self.assertEqual(matched["matched_links"][0]["be_path"], admin)

        be_any = {
            "orders": _feature(
                call_chains=[_api_chain("ANY", admin, handler="dispatch")],
                files=["app/orders.py"],
            )
        }
        via_any = _link(be_any, fe_delete)
        self.assertEqual(via_any["matched_route_count"], 1)
        self.assertEqual(via_any["matched_links"][0]["be_handler"], "dispatch")

    def test_third_frontend_feature_is_not_overwritten(self) -> None:
        path = "/admin/v3/orders/{order_id}"
        be = {"orders": _feature(call_chains=[_api_chain("POST", path)], files=["app/orders.py"])}
        fe = {}
        for name, line in (("orders_a", 1), ("orders_b", 2), ("orders_c", 3)):
            fe[name] = _feature(
                entries=[
                    {
                        "kind": "call",
                        "method": "POST",
                        "path": "/admin/v3/orders/${id}",
                        "file": f"src/{name}.ts",
                        "line": line,
                        "handler": name,
                    }
                ],
                files=[f"src/{name}.ts"],
            )
        linked = _link(be, fe)
        features = linked["unified_features"]
        self.assertEqual(set(features), {"orders", "orders_fe", "orders_fe2"})
        self.assertEqual(
            {features[key]["fe_key"] for key in features},
            {"orders_a", "orders_b", "orders_c"},
        )

    def test_impact_includes_seed_file_and_prunes_cross_dir_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            graph_dir = Path(tmp)
            graph = {
                "nodes": [
                    {
                        "id": "handler",
                        "label": "create_leave",
                        "source_file": "app/api/routes/leave.py",
                        "source_location": "L10",
                    },
                    {
                        "id": "other",
                        "label": "unrelated_caller",
                        "source_file": "app/other.py",
                        "source_location": "L2",
                    },
                ],
                "links": [
                    {
                        "source": "other",
                        "target": "handler",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                    }
                ],
            }
            (graph_dir / "graph.json").write_text(json.dumps(graph), encoding="utf-8")
            codemap = {
                "mode": "single",
                "graph_dir": str(graph_dir),
                "file_to_feature": {"app/api/routes/leave.py": "leave"},
                "features": {
                    "leave": {
                        "call_chains": [
                            {
                                "kind": "api",
                                "file": "app/api/routes/leave.py",
                                "handler": "create_leave",
                                "method": "POST",
                                "full_path": "/api/v1/leaves",
                                "path": "/api/v1/leaves",
                                "line": 10,
                            }
                        ]
                    }
                },
            }
            result = callgraph.query_impact(graph_dir, "create_leave", codemap, depth=4)
            self.assertEqual(result["impacted_features"], ["leave"])
            self.assertEqual(result["impacted_apis"][0]["path"], "/api/v1/leaves")
            self.assertEqual(result["impacted_apis"][0]["handler"], "create_leave")
            callers = {item["symbol"] for item in result["impacted_symbols"]}
            self.assertNotIn("unrelated_caller", callers)

    def test_impact_follows_depends_and_implements_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            py_repo = root / "py"
            py_graph = root / "py-graph"
            py_graph.mkdir()
            _write(
                py_repo / "app" / "api" / "routes" / "leave.py",
                "from fastapi import APIRouter, Depends\n"
                "router = APIRouter()\n"
                "def get_current_user():\n"
                "    return {}\n"
                "@router.post('/leaves')\n"
                "def create_leave(user=Depends(get_current_user)):\n"
                "    return user\n",
            )
            (py_graph / "graph.json").write_text(
                json.dumps(
                    {
                        "nodes": [
                            {"id": "py_handler", "label": "create_leave", "source_file": "app/api/routes/leave.py", "source_location": "L6"},
                            {"id": "py_dep", "label": "get_current_user", "source_file": "app/api/routes/leave.py", "source_location": "L3"},
                        ],
                        "links": [],
                    }
                ),
                encoding="utf-8",
            )
            depends = callgraph.query_impact(
                py_graph,
                "get_current_user",
                {"mode": "single", "graph_dir": str(py_graph), "repo": str(py_repo), "features": {}, "file_to_feature": {}},
                depth=4,
            )
            depends_edges = {(item["symbol"], item["relation"]) for item in depends["impacted_symbols"]}
            self.assertIn(("create_leave", "depends"), depends_edges)

            java_repo = root / "java"
            java_graph = root / "java-graph"
            java_graph.mkdir()
            iface = "src/main/java/com/example/leave/service/LeaveService.java"
            impl = "src/main/java/com/example/leave/service/impl/LeaveServiceImpl.java"
            ctrl = "src/main/java/com/example/leave/api/LeaveController.java"
            _write(
                java_repo / iface,
                "package com.example.leave.service;\n"
                "public interface LeaveService {\n"
                "    void save(int id);\n"
                "}\n",
            )
            _write(
                java_repo / impl,
                "package com.example.leave.service.impl;\n"
                "import com.example.leave.service.LeaveService;\n"
                "public class LeaveServiceImpl implements LeaveService {\n"
                "    public void save(int id) {}\n"
                "}\n",
            )
            _write(
                java_repo / ctrl,
                "package com.example.leave.api;\n"
                "public class LeaveController {\n"
                "    public void create() {}\n"
                "}\n",
            )
            (java_graph / "graph.json").write_text(
                json.dumps(
                    {
                        "nodes": [
                            {"id": "j_ctrl_file", "label": "LeaveController.java", "source_file": ctrl, "source_location": "L1"},
                            {"id": "j_iface_file", "label": "LeaveService.java", "source_file": iface, "source_location": "L1"},
                            {"id": "j_ctrl", "label": "create", "source_file": ctrl, "source_location": "L3"},
                            {"id": "j_iface", "label": "save", "source_file": iface, "source_location": "L3"},
                            {"id": "j_impl", "label": "save", "source_file": impl, "source_location": "L4"},
                        ],
                        "links": [
                            {"source": "j_ctrl_file", "target": "j_iface_file", "relation": "imports", "confidence": "EXTRACTED"},
                            {"source": "j_ctrl", "target": "j_iface", "relation": "calls", "confidence": "EXTRACTED"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            bridge = callgraph.query_impact(
                java_graph,
                "LeaveServiceImpl.java::save",
                {"mode": "single", "graph_dir": str(java_graph), "repo": str(java_repo), "features": {}, "file_to_feature": {}},
                depth=4,
            )
            bridge_edges = {(item["symbol"], item["relation"], item["file"]) for item in bridge["impacted_symbols"]}
            self.assertIn(("save", "implements_bridge", iface), bridge_edges)
            self.assertIn(("create", "calls", ctrl), bridge_edges)


class ViewerTests(unittest.TestCase):
    def test_backend_hint_beats_src_heuristic_and_uris_are_encoded(self) -> None:
        html = TEMPLATE.read_text(encoding="utf-8")
        abs_path = _js_function(html, "absPath")
        ide = _js_function(html, "ideHref")
        be_at = abs_path.find('repoHint === "be"')
        src_at = abs_path.find('.startsWith("src/")')
        self.assertGreaterEqual(be_at, 0)
        self.assertLess(be_at, src_at)
        self.assertIn("encodeFilePath(full)", ide)
        self.assertNotIn("vscode://file/${full}:", ide)
        self.assertNotIn("cursor://file/${full}:", ide)
        self.assertEqual(html.count("localStorage.getItem"), 1)
        self.assertEqual(html.count("localStorage.setItem"), 1)
        self.assertIn("function storageGet", html)
        self.assertIn("function storageSet", html)
        if not shutil.which("node"):
            return

        behavior = _node(
            "const DATA = {mode:'fullstack', primary_repo:'/work/primary', fe_repo:'/work/fe', be_repo:'/work/be'};\n"
            "const state = {ide:'vscode'};\n"
            f"{abs_path}\n{_js_function(html, 'encodeFilePath')}\n{ide}\n"
            "const out = {\n"
            "  be: absPath('src/main/java/com/Example.java', 'be'),\n"
            "  fe: absPath('src/views/Home.vue', 'fe'),\n"
            "  heuristic: absPath('src/views/Home.vue', ''),\n"
            "  plain: absPath('app/main.py', 'be'),\n"
            "};\n"
            "out.vscode = ideHref('src/my file#?.java', 4, 'be');\n"
            "state.ide = 'cursor';\n"
            "out.cursor = ideHref('src/路径 空格.ts', 2, 'be');\n"
            "console.log(JSON.stringify(out));\n"
        )
        self.assertEqual(behavior["be"], "/work/be/src/main/java/com/Example.java")
        self.assertEqual(behavior["fe"], "/work/fe/src/views/Home.vue")
        self.assertEqual(behavior["heuristic"], "/work/fe/src/views/Home.vue")
        self.assertEqual(behavior["plain"], "/work/be/app/main.py")
        self.assertIn("/work/be/", behavior["vscode"])
        self.assertNotIn("/work/fe/", behavior["vscode"])
        self.assertIn("%20", behavior["vscode"])
        self.assertIn("%23", behavior["vscode"])
        self.assertIn("%3F", behavior["vscode"])
        self.assertTrue(behavior["cursor"].startswith("cursor://file/"))
        self.assertIn("%20", behavior["cursor"])
        self.assertNotIn("路径", behavior["cursor"])
        self.assertNotIn(" ", behavior["cursor"])

        storage = _node(
            "const localStorage = {getItem() { throw new Error('SecurityError'); }, setItem() { throw new Error('SecurityError'); }};\n"
            "const location = {hash: ''};\n"
            f"{_js_function(html, 'storageGet')}\n{_js_function(html, 'storageSet')}\n"
            "const state = {\n"
            "  flowLayout: storageGet('codemap_flow_layout') || 'grid',\n"
            "  ide: storageGet('codemap_ide') || 'cursor',\n"
            "  theme: storageGet('codemap_theme') || 'light',\n"
            "};\n"
            "storageSet('codemap_ide', 'pycharm');\n"
            "console.log(JSON.stringify(state));\n"
        )
        self.assertEqual(storage, {"flowLayout": "grid", "ide": "cursor", "theme": "light"})


if __name__ == "__main__":
    unittest.main()
