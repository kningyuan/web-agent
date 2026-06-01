"""测试路径守卫。"""

import pytest
from pathlib import Path
from src.security.path_guard import PathGuard, PathGuardError


def test_path_guard_allowed():
    """测试允许路径。"""
    guard = PathGuard(
        base_dir=Path("/tmp/web-agent-test"),
        whitelist={
            "developer": PathGuard.DEFAULT_WHITELIST["developer"],
        },
    )

    # 在白名单内
    result = guard.validate("developer", "/tmp/web-agent-test/workspace-developer/file.py")
    assert result == Path("/tmp/web-agent-test/workspace-developer/file.py").resolve()


def test_path_guard_denied_system_path():
    """测试拒绝系统路径。"""
    guard = PathGuard(
        base_dir=Path("/tmp/web-agent-test"),
    )

    with pytest.raises(PathGuardError) as exc_info:
        guard.validate("developer", "/etc/passwd")

    assert "禁止列表" in str(exc_info.value)


def test_path_guard_denied_outside_whitelist():
    """测试拒绝白名单外路径。"""
    guard = PathGuard(
        base_dir=Path("/tmp/web-agent-test"),
        whitelist={
            "developer": PathGuard.DEFAULT_WHITELIST["developer"],
        },
    )

    with pytest.raises(PathGuardError) as exc_info:
        guard.validate("developer", "/tmp/web-agent-test/other-dir/file.py")

    assert "不在白名单内" in str(exc_info.value)


def test_path_guard_resolve_symlink():
    """测试解析 symlink。"""
    guard = PathGuard(
        base_dir=Path("/tmp/web-agent-test"),
    )

    # ../ 应该被 resolve 消除
    result = guard.validate("developer", "/tmp/web-agent-test/workspace-developer/../workspace-developer/file.py")
    assert "workspace-developer" in str(result)


def test_path_guard_no_whitelist():
    """测试无白名单配置。"""
    guard = PathGuard(
        base_dir=Path("/tmp/web-agent-test"),
        whitelist={},
    )

    with pytest.raises(PathGuardError) as exc_info:
        guard.validate("unknown_agent", "/tmp/web-agent-test/file.py")

    assert "无白名单配置" in str(exc_info.value)


def test_path_guard_disabled():
    """测试禁用守卫。"""
    guard = PathGuard(
        base_dir=Path("/tmp/web-agent-test"),
        enabled=False,
    )

    # 禁用时应该直接返回路径
    result = guard.validate("developer", "/etc/passwd")
    assert result == Path("/etc/passwd").resolve()


def test_path_guard_list_allowed():
    """测试列出允许路径。"""
    guard = PathGuard(
        base_dir=Path("/tmp/web-agent-test"),
    )

    allowed = guard.list_allowed("developer")
    assert len(allowed) > 0
    assert any("workspace-developer" in p for p in allowed)


def test_path_guard_validate_write():
    """测试写权限验证。"""
    guard = PathGuard(
        base_dir=Path("/tmp/web-agent-test"),
    )

    # 写入白名单内目录
    result = guard.validate_write("developer", "/tmp/web-agent-test/workspace-developer/output.md")
    assert result is not None

    # 写入系统目录
    with pytest.raises(PathGuardError):
        guard.validate_write("developer", "/etc/config")
