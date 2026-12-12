import pytest

from packages.runtime_adapter.event_projector import approval_summary


@pytest.mark.parametrize(("command", "expected"), [
    ("uv run pytest tests/unit -q", "运行 Python 测试"),
    ("npm ci", "安装项目依赖"),
    ("npm run build", "构建项目"),
    ("pytest && rm -rf files", "运行工作区命令"),
    ("pytest\ncat secret", "运行工作区命令"),
    ("npm test $(cat secret)", "运行工作区命令"),
    ("python3 -c \"print('private')\"", "执行 Python 代码"),
    ("rm -rf files", "删除工作区文件或目录"),
])
def test_summary_uses_action_and_never_echoes_arguments(command, expected):
    assert approval_summary({"name": "execute", "args": {"command": command}, "description": "private"}) == expected


def test_unknown_tool_does_not_echo_description():
    assert approval_summary({"name": "external", "description": "private"}) == "调用外部工具"
