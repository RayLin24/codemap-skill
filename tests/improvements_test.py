"""Regression tests for monorepo staleness, CLI trace/impact, narrative validation,
Markdown/Mermaid rendering, offline viewer UX, and xfg loop/rule fixes.

Runs without uvx:
    python -m unittest tests/improvements_test.py -v
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import callgraph  # noqa: E402
import codemap  # noqa: E402
import render  # noqa: E402
import validator  # noqa: E402
import xfg_map  # noqa: E402

TOY = ROOT / "examples" / "toy-fullstack"
TEMPLATE = ROOT / "templates" / "viewer_template.html"


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout.strip()


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "test@example.invalid")
    _git(path, "config", "user.name", "Codemap Test")


class MonorepoStalenessTests(unittest.TestCase):
    def test_monorepo_subdir_changes_and_git_exclude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mono = Path(tmp) / "workspace"
            be = mono / "leave-demo-api"
            fe = mono / "leave-demo-web"
            _init_repo(mono)
            (be / "app" / "services").mkdir(parents=True)
            (fe / "src" / "views").mkdir(parents=True)
            (be / "app" / "services" / "leave_service.py").write_text("x = 1\n", encoding="utf-8")
            (fe / "src" / "views" / "LeavePage.vue").write_text("<template/>\n", encoding="utf-8")
            _git(mono, "add", ".")
            _git(mono, "commit", "-q", "-m", "initial")
            base = _git(mono, "rev-parse", "HEAD")

            # Committed change in backend subdir + uncommitted change in frontend subdir
            (be / "app" / "services" / "leave_service.py").write_text("x = 2\n", encoding="utf-8")
            _git(mono, "add", ".")
            _git(mono, "commit", "-q", "-m", "update backend")
            (fe / "src" / "views" / "LeavePage.vue").write_text("<template>v2</template>\n", encoding="utf-8")

            be_changed = callgraph.git_changed_files_since(be, base)
            fe_changed = callgraph.git_changed_files_since(fe, base)
            self.assertEqual(be_changed, ["app/services/leave_service.py"])
            self.assertEqual(fe_changed, ["src/views/LeavePage.vue"])

            # ensure_git_exclude on a monorepo subdirectory keeps git status clean
            added = callgraph.ensure_git_exclude(be, ".codemap/")
            self.assertTrue(added)
            (be / ".codemap").mkdir()
            (be / ".codemap" / "codemap.json").write_text("{}", encoding="utf-8")
            status = _git(mono, "status", "--short")
            self.assertNotIn(".codemap", status)
            self.assertFalse(callgraph.ensure_git_exclude(be, ".codemap/"))

    def test_compute_stale_features_separates_fe_be_and_propagates_shared_backend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            be = Path(tmp) / "api"
            fe = Path(tmp) / "web"
            be.mkdir()
            fe.mkdir()
            data = {
                "mode": "fullstack",
                "backend": {
                    "repo": str(be),
                    "git": {"full_commit": "a" * 40},
                    "file_to_feature": {"app/orders.py": "orders"},
                },
                "frontend": {
                    "repo": str(fe),
                    "git": {"full_commit": "b" * 40},
                    "file_to_feature": {"src/billing.ts": "billing"},
                },
                "unified_features": {
                    "orders": {"be_key": "orders", "fe_key": "orders_a"},
                    "orders_fe": {"be_key": "orders", "fe_key": "orders_b"},
                    "payments": {"be_key": "payments", "fe_key": "billing"},
                },
            }

            def fake_changed(repo: Path, _prev: str) -> list[str]:
                return ["app/orders.py"] if repo == be else []

            with patch.object(codemap, "git_changed_files_since", side_effect=fake_changed):
                stale = codemap.compute_stale_features(data, data)
            self.assertEqual(stale, ["orders", "orders_fe"])


class CliTraceAndImpactTests(unittest.TestCase):
    def test_match_trace_features_covers_full_path_method_pages_handlers_and_tables(self) -> None:
        features = {
            "leave": {
                "name_hints": ["请假管理"],
                "menu_groups": ["人事管理"],
                "tables": {"leave_requests": ["R", "W"]},
                "fe_pages": [{"path": "/hr/leaves", "title": "请假申请", "file": "src/views/leaves/LeavePage.vue"}],
                "be_apis": [
                    {
                        "method": "POST",
                        "path": "/leaves/{leave_id}/approve",
                        "full_path": "/api/v1/leaves/{leave_id}/approve",
                        "handler": "approve_leave",
                        "summary": "审批请假",
                        "file": "app/api/routes/leave.py",
                    }
                ],
                "fullstack_links": [
                    {
                        "method": "POST",
                        "be_path": "/api/v1/leaves/{leave_id}/approve",
                        "fe_url": "/api/v1/leaves/${leaveId}/approve",
                        "be_handler": "approve_leave",
                        "fe_handler": "approveLeaveRequest",
                        "be_file": "app/api/routes/leave.py",
                        "fe_file": "src/api/leaveApi.ts",
                    }
                ],
            }
        }
        for q in (
            "leave",
            "POST /api/v1/leaves/{leave_id}/approve",
            "/api/v1/leaves",
            "/hr/leaves",
            "approve_leave",
            "approveLeaveRequest",
            "leave_requests",
        ):
            hits = codemap.match_trace_features(features, q)
            self.assertEqual([k for k, _ in hits], ["leave"], f"failed for query={q!r}")

    def test_impact_filters_matched_links_by_http_method_and_warns_when_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gdir = root / "graph"
            gdir.mkdir()
            (gdir / "graph.json").write_text(
                json.dumps(
                    {
                        "nodes": [
                            {"id": "svc", "label": "fetch_order", "source_file": "app/svc.py", "source_location": "L5"},
                            {"id": "api", "label": "get_order", "source_file": "app/api.py", "source_location": "L10"},
                        ],
                        "links": [
                            {"source": "api", "target": "svc", "relation": "calls", "confidence": "EXTRACTED"},
                            {"source": "api", "target": "svc", "relation": "imports", "confidence": "EXTRACTED"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            cm = {
                "mode": "fullstack",
                "backend": {
                    "graph_dir": str(gdir),
                    "file_to_feature": {"app/api.py": "orders", "app/svc.py": "orders"},
                    "features": {
                        "orders": {
                            "call_chains": [
                                {
                                    "kind": "api",
                                    "method": "GET",
                                    "path": "/orders/{id}",
                                    "full_path": "/api/v1/orders/{id}",
                                    "handler": "get_order",
                                    "file": "app/api.py",
                                    "line": 10,
                                }
                            ]
                        }
                    },
                },
                "frontend": {"graph_dir": str(root / "missing-fe-graph"), "file_to_feature": {}, "features": {}},
                "matched_links": [
                    {
                        "fe_feature": "orders_ui",
                        "fe_url": "/api/v1/orders/${id}",
                        "fe_file": "src/api/orders.ts",
                        "method": "GET",
                        "be_path": "/api/v1/orders/{id}",
                        "norm_path": "/orders/{param}",
                    },
                    {
                        "fe_feature": "orders_ui",
                        "fe_url": "/api/v1/orders/${id}",
                        "fe_file": "src/api/deleteOrders.ts",
                        "method": "DELETE",
                        "be_path": "/api/v1/orders/{id}",
                        "norm_path": "/orders/{param}",
                    },
                ],
            }
            res = callgraph.query_impact(gdir, "fetch_order", cm, depth=3)
            files = [p["file"] for p in res["impacted_pages"]]
            self.assertEqual(files, ["src/api/orders.ts"])

            # CLI cmd_impact prints a helpful message when no seed matches
            out_dir = root / "repo" / ".codemap"
            out_dir.mkdir(parents=True)
            (out_dir / "codemap.json").write_text(json.dumps(cm), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                args = type("Args", (), {"repo": str(root / "repo"), "out": None, "outside": False, "symbol": "no_such_symbol", "depth": 4})()
                codemap.cmd_impact(args)
            self.assertIn("No symbol or file matched 'no_such_symbol'", buf.getvalue())


class NarrativeValidatorTests(unittest.TestCase):
    def test_toy_sample_narratives_pass_strict_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / ".codemap"
            nar_dir = out_dir / "narrative"
            nar_dir.mkdir(parents=True)
            for src in (TOY / "sample-narratives").glob("*.json"):
                shutil.copy2(src, nar_dir / src.name)
            cm = {
                "mode": "fullstack",
                "frontend": {"repo": str(TOY / "leave-demo-web")},
                "backend": {"repo": str(TOY / "leave-demo-api")},
                "unified_features": {"leave": {}},
            }
            report = validator.validate_codemap(out_dir, cm)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["error_count"], 0, report)
            self.assertEqual(report["warning_count"], 0, report)

    def test_validator_catches_hallucinations_corrupt_json_orphans_and_prose_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            (repo / "app").mkdir(parents=True)
            (repo / "app" / "svc.py").write_text("line1\nline2\n", encoding="utf-8")
            out_dir = repo / ".codemap"
            nar_dir = out_dir / "narrative"
            nar_dir.mkdir(parents=True)

            (nar_dir / "_overview.json").write_text("{bad json", encoding="utf-8")
            (nar_dir / "typo_orphan.json").write_text(
                json.dumps({"zh_name": "孤儿模块", "one_liner": "说明"}), encoding="utf-8"
            )
            (nar_dir / "orders.json").write_text(
                json.dumps(
                    {
                        "zh_name": "订单",
                        "one_liner": "调用 /api/v1/orders 接口处理订单",
                        "flow": [
                            {
                                "actor": "robot",
                                "title": "读取 app/svc.py 文件",
                                "code": [
                                    {"file": "app/svc.py", "line": 999},
                                    {"file": "app/nonexistent.py", "line": 1},
                                    {"file": "../../etc/passwd", "line": 1},
                                ],
                            },
                            {"kind": "loop", "title": "循环检查", "steps": [{"title": "子步骤", "code": {"file": "app/svc.py", "line": 2}}]},
                        ],
                        "sequence_mermaid": "flowchart LR\n A-->B",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            cm = {"mode": "single", "repo": str(repo), "repo_role": "backend", "features": {"orders": {}}}
            report = validator.validate_codemap(out_dir, cm)
            self.assertFalse(report["ok"])
            msgs = [f"{i['level']}:{i['file']}:{i['field']}:{i['message']}" for i in report["issues"]]
            joined = "\n".join(msgs)
            self.assertIn("invalid JSON", joined)
            self.assertIn("orphan narrative", joined)
            self.assertIn("exceeds file length", joined)
            self.assertIn("does not exist", joined)
            self.assertIn("escapes repository root", joined)
            self.assertIn("unknown actor", joined)
            self.assertIn("sequenceDiagram", joined)
            self.assertIn("/api/v1/orders", joined)

            health = validator.inspect_narrative_files(out_dir, ["orders"])
            self.assertEqual(health["invalid"], ["_overview.json"])
            self.assertEqual(health["orphans"], ["typo_orphan.json"])


class RenderAndViewerTests(unittest.TestCase):
    def test_mermaid_id_distinguishes_cjk_prefixed_layers_and_escapes_markdown(self) -> None:
        self.assertNotEqual(render.mermaid_id("前端_src/api"), render.mermaid_id("后端_src/api"))
        self.assertNotEqual(render.mermaid_id("前端_(根目录)"), render.mermaid_id("后端_(根目录)"))
        self.assertNotEqual(render.mermaid_id("end").lower(), "end")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            view = {
                "title": "Test",
                "generated_at": "2026-12-25",
                "git_label": "abc",
                "overview": {},
                "metrics": {"features": 1, "code_files": 2, "matched_routes": 0, "tables": 1, "pruned_ghosts": 0},
                "layers": [
                    {"repo_tag": "前端", "name": "src/api", "file_count": 1, "symbol_count": 2, "depends_on": {"src/utils": 1}, "depends_on_str": "src/utils(1)", "desc": "a | b\nc"},
                    {"repo_tag": "后端", "name": "src/api", "file_count": 1, "symbol_count": 2, "depends_on": {"src/utils": 2}, "depends_on_str": "src/utils(2)", "desc": "x | y"},
                ],
                "features": [
                    {
                        "key": "leave",
                        "zh_name": "请假",
                        "menu_group": "人事",
                        "one_liner": "支持 A | B 审批",
                        "has_narrative": True,
                        "file_count": 2,
                        "entry_count": 1,
                        "table_count": 1,
                        "tables": {"leave_requests": ["R", "W"]},
                        "narrative": {
                            "tldr": ["干什么的：提供请假流程", "怎么用：填写并提交"],
                            "tables": ["raw_table_str", {"name": "leave_requests", "ops": "R/W", "desc": "含 | 管道符\n与换行"}],
                        },
                    }
                ],
                "all_tables": [{"name": "leave_requests", "features": ["leave"], "ops": "R/W", "desc": "a | b"}],
                "smells": [],
            }
            render.write_modules_md(view, out_dir)
            modules_md = (out_dir / "MODULES.md").read_text(encoding="utf-8")
            self.assertIn(render.mermaid_id("前端_src/api"), modules_md)
            self.assertIn(render.mermaid_id("后端_src/api"), modules_md)
            self.assertIn(r"a \| b c", modules_md)

            flow_path = out_dir / "flows" / "leave.md"
            render.write_feature_flow_md(view["features"][0], flow_path)
            flow_md = flow_path.read_text(encoding="utf-8")
            self.assertIn("- **干什么的：** 提供请假流程", flow_md)
            self.assertNotIn("干什么的：干什么的", flow_md)
            self.assertIn(r"含 \| 管道符 与换行", flow_md)
            self.assertIn("`raw_table_str`", flow_md)

    def test_viewer_template_has_ime_safe_filters_clipboard_fallback_and_full_search(self) -> None:
        html = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("function copyText(", html)
        self.assertIn('document.execCommand("copy")', html)
        self.assertIn("compositionstart", html)
        self.assertIn('id="fsTableBody"', html)
        self.assertIn('id="tblTableBody"', html)
        self.assertIn("collectTreeMatches", html)
        self.assertIn('window.addEventListener("popstate"', html)

        if not shutil.which("node"):
            return
        # Run JS logic checks under Node for tldrHtml prefix dedup and bad hash tolerance
        script = (
            "const esc = s => String(s == null ? '' : s);\n"
            "const txt = s => esc(s);\n"
            "const icon = () => '';\n"
            "const DATA = {mode: 'single', features: [{key: 'leave'}]};\n"
            "const state = {view: 'overview', tab: 'flow'};\n"
            "const location = {hash: '#feature/%E0%A4%A'};\n"
            + html[html.index("function tldrHtml(") : html.index("function ruleCards(")]
            + html[html.index("function readHash(") : html.index("function navigate(")]
            + "readHash();\n"
            "const out = {view: state.view, tldr: tldrHtml(['干什么的：做审批'])};\n"
            "console.log(JSON.stringify(out));\n"
        )
        proc = subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True, encoding="utf-8")
        res = json.loads(proc.stdout)
        self.assertEqual(res["view"], "overview")
        self.assertNotIn("干什么的：做审批", res["tldr"])
        self.assertIn("做审批", res["tldr"])


class XfgMapFixesTests(unittest.TestCase):
    def test_loop_flow_steps_and_array_code_refs_without_input_mutation(self) -> None:
        narrative = {
            "zh_name": "请假审批",
            "flow": [
                {"title": "提交申请", "code": [{"symbol": "submit", "file": "app/svc.py", "note": "提交入口"}]},
                {
                    "kind": "loop",
                    "title": "逐条复核",
                    "steps": [
                        {"title": "核对额度", "code": [{"symbol": "check_quota", "file": "app/svc.py", "note": "核对余额"}]},
                        {"kind": "decision", "question": "余额够吗？", "yes": "通过", "no": "拒绝"},
                    ],
                },
            ],
            "rules": [
                {
                    "title": "多处校验规则",
                    "desc": "两处共同校验",
                    "code": [
                        {"symbol": "submit", "file": "app/other.py"},
                        {"symbol": "check_quota", "file": "app/svc.py"},
                    ],
                }
            ],
            "pitfalls": [],
        }
        snapshot = copy.deepcopy(narrative)
        refs = xfg_map.code_refs(narrative)
        self.assertTrue(any(r.get("symbol") == "check_quota" for r in refs))
        self.assertEqual(xfg_map.blurb_for("check_quota", "app/svc.py", narrative), "核对余额")

        model = {
            "classes": [
                {
                    "token": "LeaveSvc",
                    "name": "LeaveSvc",
                    "file": "app/svc.py",
                    "role": "service",
                    "methods": [
                        {"name": "submit", "token": "LeaveSvc.submit", "blurb": "", "line": 1},
                        {"name": "check_quota", "token": "LeaveSvc.check_quota", "blurb": "", "line": 5},
                    ],
                    "omitted": 0,
                }
            ],
            "edges": [],
            "narrative": narrative,
            "zh_name": "请假审批",
            "project": "Demo",
            "tables": {},
            "primary_tree": [],
        }
        flow_mmd = xfg_map.build_flow(model, {"LeaveSvc": "newc"}, "s1")
        self.assertIn("核对额度", flow_mmd)
        self.assertIn("-.->|逐条复核|", flow_mmd)
        # Input narrative dicts must not be mutated with internal _ids keys
        self.assertEqual(narrative, snapshot)

        # List-form code refs in rules should match the class doc card
        _tree, docs = xfg_map.build_docs_and_tree(model, {"LeaveSvc": ("new", "新增", "newc")}, "s1", None)
        self.assertIn("多处校验规则", docs[0]["body"])

    def test_missing_node_raises_system_exit_not_file_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "m.json"
            data.write_text("{}", encoding="utf-8")
            with patch.object(xfg_map.shutil, "which", return_value=None):
                with self.assertRaises(SystemExit) as ctx:
                    xfg_map.run_build(data, Path(tmp), True, "demo")
            self.assertIn("node is required", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
