"""Minimal end-to-end smoke test for codemap using the synthetic toy full-stack example."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODEMAP_PY = ROOT / "scripts" / "codemap.py"
TOY_DIR = ROOT / "examples" / "toy-fullstack"


def run(cmd: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise AssertionError(f"Command failed ({proc.returncode}): {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return proc.stdout


def main() -> None:
    if not shutil.which("uvx"):
        raise SystemExit("uvx not found on PATH; cannot run full AST smoke test")

    with tempfile.TemporaryDirectory(prefix="codemap-smoke-") as tmp:
        work = Path(tmp)
        toy_copy = work / "toy-fullstack"
        shutil.copytree(TOY_DIR, toy_copy)
        be_repo = toy_copy / "leave-demo-api"

        # Initialize a local git repo to verify .git/info/exclude zero-pollution behavior
        run(["git", "init", "-q"], cwd=be_repo)
        run(["git", "config", "user.email", "smoke@example.invalid"], cwd=be_repo)
        run(["git", "config", "user.name", "Smoke Test"], cwd=be_repo)
        run(["git", "add", "."], cwd=be_repo)
        run(["git", "commit", "-q", "-m", "initial commit"], cwd=be_repo)

        # 1. analyze
        out_analyze = run([sys.executable, str(CODEMAP_PY), "analyze", str(be_repo)])
        assert "mode=fullstack" in out_analyze, out_analyze
        assert "matched_routes=3" in out_analyze, out_analyze
        assert "tables=1" in out_analyze, out_analyze

        # 2. git status must remain completely clean
        git_st = run(["git", "status", "--short"], cwd=be_repo).strip()
        assert git_st == "", f"git status polluted: {git_st}"
        exclude_text = (be_repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        assert ".codemap/" in exclude_text

        # 3. copy sample narratives and run render
        nar_dir = be_repo / ".codemap" / "narrative"
        for f in (toy_copy / "sample-narratives").glob("*.json"):
            shutil.copy2(f, nar_dir / f.name)

        out_render = run([sys.executable, str(CODEMAP_PY), "render", str(be_repo)])
        assert "narratives=1/1" in out_render, out_render

        # 4. trace & impact & status
        out_trace = run([sys.executable, str(CODEMAP_PY), "trace", "leave", "--repo", str(be_repo)])
        assert "leave_requests" in out_trace, out_trace
        assert "POST /api/v1/leaves/{leave_id}/approve" in out_trace, out_trace
        assert "src/views/leaves/LeavePage.vue" in out_trace, out_trace

        out_impact = run([sys.executable, str(CODEMAP_PY), "impact", "LeaveService", "--repo", str(be_repo), "--depth", "4"])
        assert "Impacted Features: leave" in out_impact, out_impact
        assert "POST /api/v1/leaves/{leave_id}/approve" in out_impact, out_impact

        out_status = run([sys.executable, str(CODEMAP_PY), "status", str(be_repo)])
        assert "OVERVIEW: yes" in out_status, out_status
        assert "MISSING (0): none" in out_status, out_status

        # 5. verify generated artifacts
        codemap_dir = be_repo / ".codemap"
        for req in ("codemap.json", "MODULES.skeleton.md", "MODULES.md", "codemap.html", "flows/leave.md"):
            p = codemap_dir / req
            assert p.is_file() and p.stat().st_size > 0, f"missing artifact: {p}"

        html_text = (codemap_dir / "codemap.html").read_text(encoding="utf-8")
        assert "__CODEMAP_JSON__" not in html_text
        assert "__PAGE_TITLE__" not in html_text
        assert "请假申请与审批" in html_text

        cm_json = json.loads((codemap_dir / "codemap.json").read_text(encoding="utf-8"))
        assert cm_json["mode"] == "fullstack"
        assert cm_json["matched_route_count"] == 3
        page_files = [
            pg.get("file")
            for feat in cm_json.get("unified_features", {}).values()
            for pg in feat.get("fe_pages") or []
        ]
        assert "src/views/leaves/LeavePage.vue" in page_files, page_files
        api_paths = [
            api.get("full_path") or api.get("path")
            for feat in cm_json.get("unified_features", {}).values()
            for api in feat.get("be_apis") or []
        ]
        assert "/api/v1/leaves/{leave_id}/approve" in api_paths, api_paths

        # 6. verify --skip-graphify re-aggregation works cleanly
        out_skip = run([sys.executable, str(CODEMAP_PY), "analyze", str(be_repo), "--skip-graphify"])
        assert "OK  mode=fullstack" in out_skip, out_skip

    print("SMOKE_TEST_PASS: analyze, render, trace, impact, status, --skip-graphify, and git-exclude all passed.")


if __name__ == "__main__":
    main()
