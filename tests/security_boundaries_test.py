"""Security-boundary tests that do not need uvx or graphifyy.

Each case is a malicious or abusive input that used to be accepted:
path-escaping slugs, HTML in names and titles, git refs that are options,
JetBrains URIs that inject arguments or UNC paths, and map HTML that would
have been executed by validate-map.js.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import callgraph  # noqa: E402
import open_jetbrains  # noqa: E402
import render  # noqa: E402
import xfg_map  # noqa: E402

VALIDATOR = ROOT / "vendor" / "xfg-coding-map" / "scripts" / "validate-map.js"
BUILD_MAP = ROOT / "vendor" / "xfg-coding-map" / "scripts" / "build-map.mjs"
TEMPLATE = ROOT / "vendor" / "xfg-coding-map" / "assets" / "code-map-template.html"
EXAMPLE = ROOT / "vendor" / "xfg-coding-map" / "assets" / "example-map.json"

XSS_NAME = '<img src=x onerror=alert(1)>'
XSS_ZH = "<script>alert(1)</script>"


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
    _git(path, "config", "user.email", "security@example.invalid")
    _git(path, "config", "user.name", "Security Test")
    # Prove our commands override the default that octal-escapes CJK paths.
    _git(path, "config", "core.quotepath", "true")


class SlugTests(unittest.TestCase):
    def test_require_slug_rejects_traversal(self) -> None:
        for raw in ("../../evil", "..", "/tmp/pwn", "foo/bar", "foo\\bar", "a b", ".hidden", "-flag", ""):
            with self.assertRaises(SystemExit):
                xfg_map.require_slug(raw, "--slug")

    def test_allocate_map_dir_stays_under_xfg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            dest = xfg_map.allocate_map_dir(out, "leave-s5")
            root = (out / "xfg").resolve()
            self.assertTrue(dest.is_relative_to(root))
            self.assertEqual(dest.name, "leave-s5")

    def test_generate_refuses_slug_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "out"
            out.mkdir()
            marker = tmp_path / "evil"
            with self.assertRaises(SystemExit) as ctx:
                xfg_map.generate(tmp_path, out, data_file=tmp_path / "missing.json", slug="../../evil")
            self.assertIn("unsafe slug", str(ctx.exception))
            self.assertFalse(marker.exists())
            self.assertFalse((out / "xfg").exists())

    def test_hand_json_meta_slug_cannot_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data = tmp_path / "hand.json"
            data.write_text(json.dumps({"meta": {"slug": "../../evil"}}), encoding="utf-8")
            out = tmp_path / "out"
            out.mkdir()
            with self.assertRaises(SystemExit) as ctx:
                xfg_map.generate(tmp_path, out, data_file=data)
            self.assertIn("unsafe slug", str(ctx.exception))
            self.assertEqual(list(tmp_path.rglob("evil*")), [])


class XssTests(unittest.TestCase):
    def _model(self) -> dict:
        attack = XSS_NAME
        return {
            "classes": [
                {
                    "token": "Svc",
                    "name": attack,
                    "file": f"app/{attack}.py",
                    "role": "service",
                    "methods": [{"name": attack, "token": "Svc.m", "blurb": XSS_ZH, "line": 1}],
                    "omitted": 0,
                }
            ],
            "edges": [],
            "narrative": {"zh_name": XSS_ZH, "rules": [], "pitfalls": []},
            "zh_name": XSS_ZH,
            "project": XSS_ZH,
            "tables": {},
        }

    def test_docs_tree_and_s3_tour_escape_attacker_text(self) -> None:
        model = self._model()
        styles = {"Svc": xfg_map.style_for("s3", "service", None)}
        tree, docs = xfg_map.build_docs_and_tree(model, styles, "s3", None)
        tour = xfg_map.build_tour(model["classes"], "s3", model, None)
        xfg_map.reconcile_tour(tree, tour)
        blob = json.dumps({"tree": tree, "docs": docs, "tour": tour}, ensure_ascii=False)
        self.assertNotIn("<img", blob)
        self.assertNotIn("<script", blob)
        self.assertIn("&lt;img", docs[0]["t"])
        self.assertIn("&lt;img", docs[0]["f"])
        self.assertIn("&lt;script&gt;", tour[0]["text"])
        self.assertIn("<b>", docs[0]["body"])
        self.assertTrue(any("<code>" in stop["text"] for stop in tour))

        def names(nodes: list[dict]) -> list[str]:
            found: list[str] = []
            for node in nodes:
                found.append(node["n"])
                found.extend(names(node.get("children") or []))
            return found

        shown = names(tree)
        self.assertTrue(any("&lt;img" in name for name in shown))
        self.assertTrue(any("&lt;script&gt;" in name for name in shown))
        self.assertFalse(any("<img" in name or "<script" in name for name in shown))
        # Attribute breakout in the tour title, which the template puts in title="...".
        self.assertNotIn('"', tour[1]["title"])
        self.assertIn("&lt;", tour[1]["title"])

    def test_viewer_title_and_json_are_not_chained(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "codemap.html"
            view = {
                "title": "</title><script>alert(1)</script> __CODEMAP_JSON__",
                "marker": "KEEP_JSON",
                "note": "</script><img src=x onerror=alert(1)>",
            }
            render.write_viewer_html(view, out)
            html = out.read_text(encoding="utf-8")
            title = re.search(r"<title>(.*?)</title>", html, re.S)
            self.assertIsNotNone(title)
            shown = title.group(1)
            self.assertIn("__CODEMAP_JSON__", shown)
            self.assertNotIn("KEEP_JSON", shown)
            self.assertNotIn("<script", shown)
            self.assertIn("&lt;/title&gt;", shown)
            self.assertNotIn("__PAGE_TITLE__", html)
            self.assertEqual(html.count("KEEP_JSON"), 1)
            self.assertNotIn("</script><img", html)
            self.assertIn("\\u003c/script\\u003e", html)
            self.assertIn("window.__CODEMAP_DATA__ = {", html)

            safe = {"title": "Ok", "note": "__PAGE_TITLE__"}
            render.write_viewer_html(safe, out)
            html = out.read_text(encoding="utf-8")
            self.assertEqual(re.search(r"<title>(.*?)</title>", html).group(1), "Ok · CodeMap")
            self.assertIn('"__PAGE_TITLE__"', html)


class JetBrainsUriTests(unittest.TestCase):
    def test_rejects_flags_and_unc_without_stat(self) -> None:
        unc = "pycharm://open?file=" + quote("\\\\evil\\share\\a.py", safe="")
        with patch("open_jetbrains.Path.is_file", side_effect=AssertionError("must not stat UNC")):
            self.assertIsNone(open_jetbrains.jetbrains_target(unc))
            self.assertIsNone(open_jetbrains.jetbrains_target("pycharm://open?file=-diff"))
            self.assertIsNone(open_jetbrains.jetbrains_target("webstorm://open?file=--inspect"))
            self.assertIsNone(open_jetbrains.jetbrains_target("idea://open?file=" + quote("//evil/share/a.py", safe="")))
        with patch("open_jetbrains.subprocess.Popen") as popen:
            self.assertEqual(open_jetbrains.handle_uri("pycharm://open?file=-diff"), 1)
            popen.assert_not_called()

    def test_single_decode_only_and_argv_separator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "mod.py"
            target.write_text("x = 1\n", encoding="utf-8")
            once = "pycharm://open?file=" + quote(str(target), safe="/") + "&line=42"
            opened = open_jetbrains.jetbrains_target(once)
            self.assertIsNotNone(opened)
            assert opened is not None
            self.assertEqual(opened[0], os.path.normpath(str(target)))
            self.assertEqual(opened[1], "42")

            twice = "pycharm://open?file=" + quote(quote(str(target), safe=""), safe="")
            self.assertIsNone(open_jetbrains.jetbrains_target(twice))

            with (
                patch("open_jetbrains.find_ide_executable", return_value=Path("pycharm.exe")),
                patch("open_jetbrains.subprocess.Popen") as popen,
            ):
                self.assertEqual(open_jetbrains.handle_uri(once), 0)
            argv = popen.call_args.args[0]
            self.assertEqual(argv[1:3], ["--line", "42"])
            self.assertLess(argv.index("--"), len(argv) - 1)
            self.assertEqual(argv[-1], os.path.normpath(str(target)))

    def test_strips_accidental_slash_before_windows_drive(self) -> None:
        seen: dict[str, str] = {}

        def fake_is_file(self: Path) -> bool:
            seen["path"] = str(self)
            return True

        with patch.object(Path, "is_file", fake_is_file):
            opened = open_jetbrains.jetbrains_target("idea://open?file=/D:/repo/a.py&line=7x")
        self.assertIsNotNone(opened)
        assert opened is not None
        self.assertEqual(opened[1], "7")
        self.assertFalse(seen["path"].startswith("/D:"))
        self.assertTrue(seen["path"].startswith("D:"))


class GitRefTests(unittest.TestCase):
    def test_porcelain_rename_keeps_destination(self) -> None:
        self.assertEqual(callgraph._porcelain_path("R  old.py -> new.py"), "new.py")
        self.assertEqual(callgraph._porcelain_path('R  "old.py" -> "new file.py"'), "new file.py")
        self.assertEqual(callgraph._porcelain_path("?? newdir/a.py"), "newdir/a.py")
        self.assertEqual(callgraph._porcelain_path(" M src/a.py"), "src/a.py")

    def test_refs_options_do_not_write_and_cjk_paths_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "repo"
            _init_repo(repo)
            (repo / "README.md").write_text("base\n", encoding="utf-8")
            _git(repo, "add", "README.md")
            _git(repo, "commit", "-q", "-m", "base")
            base = _git(repo, "rev-parse", "HEAD")

            name = "请假.py"
            (repo / name).write_text("a\n", encoding="utf-8")
            _git(repo, "add", name)
            _git(repo, "commit", "-q", "-m", "add cjk")
            head = _git(repo, "rev-parse", "HEAD")

            diff = xfg_map.collect_diff([repo], base, "HEAD")
            self.assertIn(name, diff["files"])
            self.assertFalse(any("\\346" in path for path in diff["files"]))

            changed = callgraph.git_changed_files_since(repo, base)
            self.assertIn(name, changed)
            self.assertFalse(any("\\346" in path for path in changed))

            _git(repo, "mv", name, "审批.py")
            (repo / "newdir").mkdir()
            (repo / "newdir" / "a.py").write_text("x\n", encoding="utf-8")
            (repo / "newdir" / "b.py").write_text("y\n", encoding="utf-8")
            dirty = callgraph.git_changed_files_since(repo, head)
            self.assertIn("审批.py", dirty)
            self.assertIn("newdir/a.py", dirty)
            self.assertIn("newdir/b.py", dirty)
            self.assertFalse(any("->" in path for path in dirty))

            marker = tmp_path / "pwned-by-git.txt"
            payload = f"--output={marker}"
            self.assertEqual(callgraph.resolve_commit(repo, payload), "")
            self.assertFalse(marker.exists())
            callgraph.git_changed_files_since(repo, payload)
            self.assertFalse(marker.exists())
            with self.assertRaises(SystemExit) as ctx:
                xfg_map.collect_diff([repo], payload, "HEAD")
            self.assertIn("unsafe", str(ctx.exception))
            self.assertFalse(marker.exists())
            # A normal ref still resolves, so the guard did not break diffs.
            self.assertEqual(callgraph.resolve_commit(repo, "HEAD"), head)


class MapEngineTests(unittest.TestCase):
    def test_template_security_level_and_validator_does_not_eval(self) -> None:
        src = VALIDATOR.read_text(encoding="utf-8")
        self.assertNotIn("new Function", src)
        self.assertNotRegex(src, r"(?<![\w.])eval\s*\(")
        template = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("securityLevel: 'strict'", template)
        self.assertNotIn("securityLevel: 'loose'", template)
        proc = subprocess.run(
            ["node", str(VALIDATOR), str(TEMPLATE)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("校验通过", proc.stdout)

    def test_validator_does_not_execute_html_literals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            marker = tmp_path / "pwned.txt"
            payload = (
                '{"title":"T","h1":"H","subtitle":"S","project":"P","docCap":"D",'
                '"slug":"ok-slug","welcomeSub":"W","stats":[{"num":"1","lbl":"L"}],'
                '"welcomeItems":[{"html":"a"},{"html":"b"}],'
                f'"pwn": require("fs").writeFileSync({json.dumps(str(marker))}, "1")}}'
            )
            html_path = tmp_path / "evil.html"
            html_path.write_text(
                "<script type=\"module\">\n"
                "/* ════════ MAP-DATA-START ════════ */\n"
                f"const MAP_META = {payload};\n"
                "const TREE = [];\nconst DOCS = [];\nconst TOUR = [];\n"
                "/* ════════ MAP-DATA-END ═ */\n"
                "</script>\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                ["node", str(VALIDATOR), str(html_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(marker.exists())

    def test_build_map_rejects_escaping_slug_and_sanitizes_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "out"
            out.mkdir()
            proc = subprocess.run(
                ["node", str(BUILD_MAP), "--data", str(EXAMPLE), "--out", str(out), "--slug", "../../evil"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse((out.parent / "evil.html").exists())
            self.assertFalse((tmp_path / "evil.html").exists())
            self.assertEqual(list(out.rglob("*.html")), [])

            # `/` cannot appear in a basename, so `*/` and `</script>` cannot
            # either. On POSIX test `<` and `*`; on Windows NTFS forbids `*<>`
            # in filenames, so test `;`, `$`, `(`, `)`, `'` which must also be
            # stripped from the generated JS comment.
            hostile = "evil;$alert(1)'.json" if sys.platform == "win32" else "evil*<alert>.json"
            data = tmp_path / hostile
            data.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
            built = subprocess.run(
                ["node", str(BUILD_MAP), "--data", str(data), "--out", str(out), "--slug", "safe-slug", "--force"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            html = (out / "safe-slug.html").read_text(encoding="utf-8")
            comment = re.search(r"由 scripts/build-map\.mjs 从 (\S+) 生成于", html)
            self.assertIsNotNone(comment)
            assert comment is not None
            self.assertRegex(comment.group(1), r"^[A-Za-z0-9._-]+$")
            self.assertNotRegex(comment.group(1), r"[<>*;$()']")
            self.assertNotIn("securityLevel: 'loose'", html)
            self.assertIn("securityLevel: 'strict'", html)


if __name__ == "__main__":
    unittest.main()
