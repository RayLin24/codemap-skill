"""Unified zero-dependency test runner for codemap-skill.

Runs:
  1. Skill manifest, SKILL.md frontmatter, and Python bytecode compilation checks.
  2. All unittest suites under tests/ (matching both *_test.py and test_*.py).
  3. End-to-end smoke_test.py (requires uvx) and xfg_map_test.py (requires uvx + node),
     unless --fast is passed.
"""

from __future__ import annotations

import argparse
import json
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / "tests"
SCRIPTS_DIR = ROOT / "scripts"


def check_integrity() -> list[str]:
    """Verify manifest.json completeness, SKILL.md frontmatter, viewer offline/JS syntax, sample JSONs, and Python syntax."""
    errors: list[str] = []

    manifest_path = ROOT / "manifest.json"
    if not manifest_path.is_file():
        errors.append("missing manifest.json")
    else:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"invalid manifest.json: {exc}")
        else:
            version_str = str(manifest.get("version") or "").strip()
            if not version_str:
                errors.append("manifest.json missing non-empty 'version'")
            elif not re.match(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$", version_str):
                errors.append(f"manifest.json 'version' is not valid semver: {version_str!r}")
            cli_rel = str(manifest.get("cli") or "").strip()
            if not cli_rel or not (ROOT / cli_rel).is_file():
                errors.append(f"manifest.json 'cli' missing or not a file: {cli_rel!r}")
            listed_files = set(manifest.get("files") or [])
            for rel in listed_files:
                target = ROOT / rel
                if not target.exists():
                    errors.append(f"manifest.json lists missing path: {rel}")
            for req_script in ("scripts/config.py", "scripts/export.py"):
                if not (ROOT / req_script).is_file():
                    errors.append(f"missing required Round 4 module: {req_script}")
            for py_file in sorted(SCRIPTS_DIR.glob("*.py")):
                rel_py = py_file.relative_to(ROOT).as_posix()
                if rel_py not in listed_files:
                    errors.append(f"manifest.json['files'] missing script: {rel_py}")

    skill_md = ROOT / "SKILL.md"
    if not skill_md.is_file():
        errors.append("missing SKILL.md")
    else:
        text = skill_md.read_text(encoding="utf-8")
        fm = re.match(r"^---\r?\n([\s\S]*?)\r?\n---", text)
        if not fm:
            errors.append("SKILL.md is missing YAML frontmatter")
        else:
            body = fm.group(1)
            if not re.search(r"^name:\s*\S+", body, re.MULTILINE):
                errors.append("SKILL.md frontmatter missing 'name'")
            if not re.search(r"^description:\s*\S+", body, re.MULTILINE):
                errors.append("SKILL.md frontmatter missing 'description'")

    viewer_tpl = ROOT / "templates" / "viewer_template.html"
    if not viewer_tpl.is_file():
        errors.append("missing templates/viewer_template.html")
    else:
        vtext = viewer_tpl.read_text(encoding="utf-8")
        for slot in ("__PAGE_TITLE__", "__CODEMAP_JSON__"):
            if slot not in vtext:
                errors.append(f"templates/viewer_template.html missing slot {slot}")
        for anchor in ("cmdPalette", "healthScoreGauge", "densityBtn", "exportOverviewMdBtn", "layerDepsCard"):
            if anchor not in vtext:
                errors.append(f"templates/viewer_template.html missing Round 4 UI anchor {anchor!r}")
        if re.search(r"<(?:script|link)\b[^>]*(?:src|href)\s*=\s*['\"]https?://", vtext, re.IGNORECASE):
            errors.append("templates/viewer_template.html must not reference external http(s):// script/link URLs")
        node_bin = shutil.which("node")
        if node_bin:
            scripts = re.findall(r"<script[^>]*>(.*?)</script>", vtext, re.DOTALL | re.IGNORECASE)
            if not scripts:
                errors.append("templates/viewer_template.html has no <script> blocks")
            else:
                # Check executable JS blocks (skip the JSON placeholder slot script).
                for idx, block in enumerate(scripts):
                    if "__CODEMAP_JSON__" in block:
                        continue
                    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
                        tf.write(block)
                        tmp_js = Path(tf.name)
                    try:
                        proc = subprocess.run(
                            [node_bin, "--check", str(tmp_js)],
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            check=False,
                        )
                        if proc.returncode != 0:
                            errors.append(f"viewer_template.html <script> #{idx} failed node --check: {proc.stderr.strip()}")
                    finally:
                        tmp_js.unlink(missing_ok=True)

    sample_nar_dir = ROOT / "examples" / "toy-fullstack" / "sample-narratives"
    if sample_nar_dir.is_dir():
        for jf in sorted(sample_nar_dir.glob("*.json")):
            try:
                parsed = json.loads(jf.read_text(encoding="utf-8"))
                if not isinstance(parsed, dict):
                    errors.append(f"sample narrative {jf.name} root must be a JSON object")
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"invalid sample narrative JSON {jf.name}: {exc}")

    for folder in (SCRIPTS_DIR, TESTS_DIR):
        for py_file in sorted(folder.glob("*.py")):
            try:
                py_compile.compile(str(py_file), doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append(f"syntax error in {py_file.relative_to(ROOT)}: {exc}")

    return errors


def run_unit_suites(verbose: bool) -> tuple[bool, int]:
    """Discover and execute every unittest suite matching *test*.py."""
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(TESTS_DIR), pattern="*test*.py", top_level_dir=str(TESTS_DIR))
    runner = unittest.TextTestRunner(verbosity=2 if verbose else 1)
    result = runner.run(suite)
    return result.wasSuccessful(), result.testsRun


def run_script_test(script: Path, label: str, required_bins: tuple[str, ...], allow_missing: bool) -> tuple[str, str]:
    """Run a standalone test script. Returns (status, detail)."""
    missing = [b for b in required_bins if not shutil.which(b)]
    if missing:
        msg = f"missing required tool(s): {', '.join(missing)}"
        if allow_missing:
            return "SKIP", msg
        return "FAIL", msg

    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0:
        detail = "\n".join(part for part in (out, err) if part)
        return "FAIL", f"{label} exited with {proc.returncode}:\n{detail}"
    summary_line = out.splitlines()[-1] if out else "ok"
    return "PASS", summary_line


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Run all codemap-skill checks and tests.")
    parser.add_argument("--fast", action="store_true", help="Skip E2E scripts that require uvx/graphifyy.")
    parser.add_argument(
        "--allow-missing-tools",
        action="store_true",
        help="Skip E2E scripts instead of failing if uvx or node is not installed.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose unittest output.")
    args = parser.parse_args()

    failed = False

    print("[1/3] Integrity checks (manifest.json, SKILL.md, py_compile) ...")
    integrity_errors = check_integrity()
    if integrity_errors:
        failed = True
        for item in integrity_errors:
            print(f"  FAIL  {item}")
    else:
        print("  PASS  manifest, SKILL.md frontmatter, and Python syntax ok")

    print("\n[2/3] Unit tests (discover *test*.py) ...", flush=True)
    ok, count = run_unit_suites(args.verbose)
    if not ok:
        failed = True
    print(f"  {'PASS' if ok else 'FAIL'}  {count} unit test(s) executed")

    if args.fast:
        print("\n[3/3] End-to-end tests: SKIPPED (--fast)")
    else:
        print("\n[3/3] End-to-end tests (smoke_test.py, xfg_map_test.py) ...")
        for script_name, reqs in (
            ("smoke_test.py", ("uvx",)),
            ("xfg_map_test.py", ("uvx", "node")),
        ):
            status, detail = run_script_test(TESTS_DIR / script_name, script_name, reqs, args.allow_missing_tools)
            print(f"  {status}  {script_name}: {detail}")
            if status == "FAIL":
                failed = True

    print("\n" + ("ALL CHECKS PASSED" if not failed else "SOME CHECKS FAILED"))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
