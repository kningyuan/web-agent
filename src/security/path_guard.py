# web-agent 路径白名单

"""
文件系统权限边界。

Agent 只能访问白名单路径。越权访问 → PermissionError。

关键防御:
- 必须 resolve() 消除 ../ 和 symlink
- 必须用绝对路径比较
- 禁止访问 /etc/, /root/, /home/ 等系统目录
"""

import os
from pathlib import Path
from typing import Optional
from dataclasses import dataclass, field

from src.core.errors import TeamError
from src.observability.logger import get_logger


class PathGuardError(TeamError):
    """路径越界错误。"""

    def __init__(self, agent_id: str, requested_path: str, reason: str):
        super().__init__(
            message=f"Agent {agent_id} 路径越界: {requested_path} ({reason})",
            code="PATH_GUARD",
            recoverable=False,
        )
        self.agent_id = agent_id
        self.requested_path = requested_path
        self.reason = reason


@dataclass
class AgentPathWhitelist:
    """Agent 路径白名单。"""
    agent_id: str
    allowed_roots: list[str]
    denied_patterns: list[str] = field(default_factory=lambda: [
        "/etc/",
        "/root/",
        "/home/",
        "/usr/",
        "/bin/",
        "/sbin/",
        "/lib/",
        "/proc/",
        "/sys/",
        "/dev/",
        "/boot/",
        "/run/",
        "/var/log/",
    ])


class PathGuard:
    """路径白名单守卫。"""

    # 默认 Agent 白名单
    DEFAULT_WHITELIST = {
        "main": AgentPathWhitelist(
            agent_id="main",
            allowed_roots=[
                "workspace-main/",
                "tasks/projects/",
                "templates/",
            ],
        ),
        "developer": AgentPathWhitelist(
            agent_id="developer",
            allowed_roots=[
                "workspace-developer/",
                "tasks/projects/",
                "templates/",
            ],
        ),
        "researcher": AgentPathWhitelist(
            agent_id="researcher",
            allowed_roots=[
                "workspace-researcher/",
                "tasks/projects/",
                "templates/",
            ],
        ),
        "tester": AgentPathWhitelist(
            agent_id="tester",
            allowed_roots=[
                "workspace-tester/",
                "tasks/projects/",
                "templates/",
            ],
        ),
        "deputy": AgentPathWhitelist(
            agent_id="deputy",
            allowed_roots=[
                "workspace-deputy/",
                "tasks/projects/",
                "templates/",
                "data/sessions/",
            ],
        ),
    }

    def __init__(
        self,
        base_dir: Optional[Path] = None,
        whitelist: Optional[dict[str, AgentPathWhitelist]] = None,
        enabled: bool = True,
        project_id: Optional[str] = None,
    ):
        self.base_dir = base_dir or Path.cwd()
        self.whitelist = whitelist or self.DEFAULT_WHITELIST
        self.enabled = enabled
        self.project_id = project_id
        self.logger = get_logger(project_id or "system", agent_id="path_guard")

    def validate(self, agent_id: str, requested_path: str) -> Path:
        """
        验证路径是否在 Agent 的白名单内。

        Args:
            agent_id: Agent ID
            requested_path: 请求的路径（可以是相对路径或绝对路径）

        Returns:
            规范化后的绝对路径

        Raises:
            PathGuardError: 路径越界
        """
        if not self.enabled:
            return Path(requested_path).resolve()

        whitelist = self.whitelist.get(agent_id)
        if not whitelist:
            self.logger.warning(
                f"Agent {agent_id} 无白名单配置，默认拒绝",
                event_type="PATH_GUARD_NO_WHITELIST",
                level="WARNING",
            )
            raise PathGuardError(
                agent_id=agent_id,
                requested_path=requested_path,
                reason="Agent 无白名单配置",
            )

        # 1. 规范化路径（消除 ../ 和 symlink）
        resolved = Path(requested_path).resolve()

        # 2. 检查是否在禁止列表中
        resolved_str = str(resolved)
        for denied in whitelist.denied_patterns:
            if resolved_str.startswith(denied):
                self.logger.warning(
                    f"路径被禁止: {resolved_str} (匹配 {denied})",
                    event_type="PATH_GUARD_DENIED",
                    level="WARNING",
                    extra={"agent_id": agent_id, "path": resolved_str, "denied_pattern": denied},
                )
                raise PathGuardError(
                    agent_id=agent_id,
                    requested_path=requested_path,
                    reason=f"路径在禁止列表中: {denied}",
                )

        # 3. 检查是否在白名单根目录内
        base_dir_str = str(self.base_dir.resolve())
        for allowed_root in whitelist.allowed_roots:
            # 拼接完整路径
            full_allowed = os.path.abspath(os.path.join(base_dir_str, allowed_root))

            if resolved_str.startswith(full_allowed):
                self.logger.debug(
                    f"路径验证通过: {resolved_str}",
                    event_type="PATH_GUARD_ALLOWED",
                    extra={"agent_id": agent_id, "path": resolved_str},
                )
                return resolved

        # 4. 都不匹配 → 拒绝
        self.logger.warning(
            f"路径越界: {resolved_str}",
            event_type="PATH_GUARD_VIOLATION",
            level="WARNING",
            extra={
                "agent_id": agent_id,
                "path": resolved_str,
                "allowed_roots": whitelist.allowed_roots,
            },
        )
        raise PathGuardError(
            agent_id=agent_id,
            requested_path=requested_path,
            reason=f"路径不在白名单内。允许: {', '.join(whitelist.allowed_roots)}",
        )

    def validate_read(self, agent_id: str, requested_path: str) -> Path:
        """验证读权限。"""
        return self.validate(agent_id, requested_path)

    def validate_write(self, agent_id: str, requested_path: str) -> Path:
        """验证写权限。"""
        # 写权限比读权限更严格：只能写入白名单目录
        resolved = self.validate(agent_id, requested_path)

        # 检查是否是目录或目录下的文件
        parent = resolved.parent
        if not parent.exists():
            # 父目录不存在，检查父目录是否在白名单内
            try:
                self.validate(agent_id, str(parent))
            except PathGuardError:
                raise PathGuardError(
                    agent_id=agent_id,
                    requested_path=requested_path,
                    reason="父目录不在白名单内，无法写入",
                )

        return resolved

    def list_allowed(self, agent_id: str) -> list[str]:
        """
        列出 Agent 允许访问的路径。

        Args:
            agent_id: Agent ID

        Returns:
            允许的路径列表
        """
        whitelist = self.whitelist.get(agent_id)
        if not whitelist:
            return []

        base_dir_str = str(self.base_dir.resolve())
        return [
            os.path.abspath(os.path.join(base_dir_str, root))
            for root in whitelist.allowed_roots
        ]
