"""Generate xfg three-pane maps from the toy leave-approval example.

Requires Node (build-map.mjs) and uvx (the same graphifyy scan as smoke_test).
Does not replace tests/smoke_test.py.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODEMAP_PY = ROOT / "scripts" / "codemap.py"
VALIDATOR = ROOT / "vendor" / "xfg-coding-map" / "scripts" / "validate-map.js"
TOY_DIR = ROOT / "examples" / "toy-fullstack"


def run(cmd: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise AssertionError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout


def validate(html: Path) -> None:
    out = run(["node", str(VALIDATOR), str(html)])
    if "校验失败" in out or "个错误" in out:
        raise AssertionError(out)
    text = html.read_text(encoding="utf-8")
    assert "MAP-DATA-START" in text and "MAP-DATA-END" in text
    assert 'src="./vendor/mermaid.min.js"' in text
    assert 'src="http' not in text
    assert (html.parent / "vendor" / "mermaid.min.js").is_file()


def main() -> None:
    local_bin = Path.home() / ".local" / "bin"
    if (local_bin / "uvx").is_file():
        os.environ["PATH"] = str(local_bin) + os.pathsep + os.environ.get("PATH", "")
    if not shutil.which("uvx"):
        raise SystemExit("uvx not found on PATH; cannot run the toy analyze")
    if not shutil.which("node"):
        raise SystemExit("node not found on PATH; cannot build the three-pane map")

    with tempfile.TemporaryDirectory(prefix="codemap-xfg-") as tmp:
        work = Path(tmp)
        toy = work / "toy-fullstack"
        shutil.copytree(TOY_DIR, toy)
        run(["git", "init", "-q"], cwd=toy)
        run(["git", "config", "user.email", "smoke@example.invalid"], cwd=toy)
        run(["git", "config", "user.name", "Smoke Test"], cwd=toy)
        (toy / ".gitignore").write_text(".codemap/\n", encoding="utf-8")
        run(["git", "add", "."], cwd=toy)
        run(["git", "commit", "-q", "-m", "initial leave demo"], cwd=toy)

        run([sys.executable, str(CODEMAP_PY), "analyze", str(toy)])
        nar = toy / ".codemap" / "narrative"
        for src in (toy / "sample-narratives").glob("*.json"):
            shutil.copy2(src, nar / src.name)

        # Existing viewer stays. --map adds the three-pane file beside it.
        rendered = run([sys.executable, str(CODEMAP_PY), "render", str(toy), "--map"])
        assert "narratives=1/1" in rendered, rendered
        assert "XFG_MAP scenario=s5" in rendered, rendered
        viewer = (toy / ".codemap" / "codemap.html").read_text(encoding="utf-8")
        assert "请假申请与审批" in viewer
        assert "__CODEMAP_JSON__" not in viewer

        s5 = toy / ".codemap" / "xfg" / "leave-s5" / "leave-s5.html"
        validate(s5)
        payload = json.loads((toy / ".codemap" / "xfg" / "leave-s5" / "leave-s5.json").read_text(encoding="utf-8"))
        assert payload["meta"]["slug"] == "leave-s5"
        assert 6 <= len(payload["tour"]) <= 10
        assert payload["tour"][0]["tree"] is None and payload["tour"][-1]["tree"] is None
        badges = {d["b"] for d in payload["docs"]}
        assert len(badges) >= 2
        blob = payload["over"] + payload["seq"] + payload["flow"]
        for needle in ("LeavePage.vue", "leaveApi.ts", "leave.py", "LeaveService", "LeaveRepository", "leave_requests"):
            assert needle in blob, needle
        assert "classDef newc" in payload["over"] and "classDef extc" in payload["over"]
        assert "classDef errc" in payload["flow"] and "classDef warnc" in payload["flow"]

        for scenario in ("s1", "s3"):
            run([sys.executable, str(CODEMAP_PY), "map", str(toy), "--scenario", scenario, "--feature", "leave", "--force"])
            validate(toy / ".codemap" / "xfg" / f"leave-{scenario}" / f"leave-{scenario}.html")
        s3 = json.loads((toy / ".codemap" / "xfg" / "leave-s3" / "leave-s3.json").read_text(encoding="utf-8"))
        assert "目标态" in s3["meta"]["subtitle"]

        # One real edit so S2/S4 have a baseline diff.
        svc = toy / "leave-demo-api" / "app" / "services" / "leave_service.py"
        svc.write_text(svc.read_text(encoding="utf-8") + "\n# days cap stays 15\n", encoding="utf-8")
        run(["git", "add", "leave-demo-api/app/services/leave_service.py"], cwd=toy)
        run(["git", "commit", "-q", "-m", "note the day cap"], cwd=toy)
        for scenario in ("s2", "s4"):
            out = run(
                [sys.executable, str(CODEMAP_PY), "map", str(toy), "--scenario", scenario, "--baseline", "HEAD~1", "--force"]
            )
            assert f"scenario={scenario}" in out, out
            html = toy / ".codemap" / "xfg" / f"leave-{scenario}" / f"leave-{scenario}.html"
            validate(html)
            data = json.loads(html.with_suffix(".json").read_text(encoding="utf-8"))
            assert data["meta"]["stats"][1]["num"] != "0"
            if scenario == "s4":
                assert "不是自动合并结论" in data["meta"]["subtitle"] or "不是自动" in json.dumps(data["tour"], ensure_ascii=False)

        # Hand-authored JSON escape hatch.
        hand = toy / ".codemap" / "xfg" / "leave-s1" / "leave-s1.json"
        run([sys.executable, str(CODEMAP_PY), "map", str(toy), "--data", str(hand), "--slug", "leave-hand", "--force"])
        validate(toy / ".codemap" / "xfg" / "leave-hand" / "leave-hand.html")

        # .codemap stays out of git.
        status = run(["git", "status", "--short"], cwd=toy).strip()
        assert status == "", status

    print("XFG_MAP_TEST_PASS: s1 s2 s3 s4 s5 and hand JSON validated; viewer still present.")


if __name__ == "__main__":
    main()
