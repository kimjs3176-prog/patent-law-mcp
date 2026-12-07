"""법령 점검 종료 상태와 실접속 시나리오의 오류 격리 회귀 시험."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.types import CallToolResult, TextContent


def _load(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("complete", "changes", "upcoming", "code"), [
    (True, [], [], 0),
    (True, [], ["scheduled"], 1),
    (False, [], [], 2),
    (False, ["new version"], [], 3),
])
def test_check_exit_code(monkeypatch, complete, changes, upcoming, code):
    mod = _load("check_law_sources")
    monkeypatch.setattr(mod.sys, "argv", ["check_law_sources.py", "--check"])
    monkeypatch.setattr(mod, "render_report", lambda _: "test report")
    monkeypatch.setattr(mod, "check_sources", lambda *a, **kw: {
        "complete": complete, "changed": changes, "upcoming_changes": upcoming,
    })
    assert mod.main() == code


def test_live_scenario_continues_after_text_tool_errors():
    mod = _load("scenario_check")
    called = []

    class Fake:
        async def list_tools(self):
            return SimpleNamespace(tools=[SimpleNamespace(name=str(i)) for i in range(34)])

        async def call_tool(self, tool, args):
            called.append(tool)
            return CallToolResult(isError=True, content=[TextContent(type="text", text="예시 도구 오류")])

    results = asyncio.run(mod.run_steps(Fake(), offline=False))
    statuses = {name: status for _, name, status, _ in results}
    assert statuses["등록번호 조회·검증"] == "FAIL"
    assert statuses["권리범위 1차 대조"] == "SKIP"
    assert statuses["판례 검색"] == "FAIL"
    assert statuses["판례 본문"] == "SKIP"
    assert "verify_tech_transfer_scope_match" in called  # 마지막 답변 품질 검증까지 진행
