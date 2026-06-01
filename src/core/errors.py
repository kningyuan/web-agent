# web-agent 核心错误分类

"""
统一错误分类体系。所有异常精确捕获，语义化错误传播。

使用方式:
    from src.core.errors import TeamError, TaskTimeoutError

    try:
        do_something()
    except TaskTimeoutError as e:
        logger.error(f"[{e.code}] {e.message}")
        if e.recoverable:
            retry()
        else:
            raise
"""

class TeamError(Exception):
    """OpenClaw 团队技能基类错误。"""

    def __init__(self, message: str, code: str, recoverable: bool = True):
        self.message = message
        self.code = code
        self.recoverable = recoverable
        super().__init__(message)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(code={self.code}, message={self.message!r}, recoverable={self.recoverable})"


class TaskTimeoutError(TeamError):
    """任务执行超时。"""

    def __init__(self, task_id: str, timeout_seconds: int):
        super().__init__(
            message=f"任务 {task_id} 执行超时（{timeout_seconds}s）",
            code="TASK_TIMEOUT",
            recoverable=True,
        )
        self.task_id = task_id
        self.timeout_seconds = timeout_seconds


class AgentCommunicationError(TeamError):
    """Agent 间通信失败（通知、ACK、响应）。"""

    def __init__(self, agent_id: str, reason: str):
        super().__init__(
            message=f"与 Agent {agent_id} 通信失败: {reason}",
            code="AGENT_COMMUNICATION",
            recoverable=True,
        )
        self.agent_id = agent_id
        self.reason = reason


class ValidationError(TeamError):
    """输入/输出验证失败。"""

    def __init__(self, field: str, reason: str):
        super().__init__(
            message=f"验证失败 [{field}]: {reason}",
            code="VALIDATION",
            recoverable=False,
        )
        self.field = field
        self.reason = reason


class LockError(TeamError):
    """文件锁冲突或死锁。"""

    def __init__(self, resource: str, reason: str):
        super().__init__(
            message=f"锁冲突 [{resource}]: {reason}",
            code="LOCK",
            recoverable=True,
        )
        self.resource = resource
        self.reason = reason


class QualityGateError(TeamError):
    """质量门禁失败。"""

    def __init__(self, layer: str, failures: list[str]):
        super().__init__(
            message=f"质量门禁 [{layer}] 失败: {'; '.join(failures)}",
            code="QUALITY_GATE",
            recoverable=True,
        )
        self.layer = layer
        self.failures = failures


class AgentNotFoundError(TeamError):
    """配置的 Agent 不存在或不可用。"""

    def __init__(self, agent_id: str):
        super().__init__(
            message=f"Agent {agent_id} 不存在或不可用",
            code="AGENT_NOT_FOUND",
            recoverable=False,
        )
        self.agent_id = agent_id


class TaskPlanError(TeamError):
    """任务规划无效（循环依赖、agent 不在团队内等）。"""

    def __init__(self, reason: str):
        super().__init__(
            message=f"任务规划无效: {reason}",
            code="TASK_PLAN",
            recoverable=False,
        )
        self.reason = reason


class EventBusError(TeamError):
    """事件总线错误。"""

    def __init__(self, reason: str):
        super().__init__(
            message=f"事件总线错误: {reason}",
            code="EVENT_BUS",
            recoverable=True,
        )
        self.reason = reason


class SessionError(TeamError):
    """会话管理错误。"""

    def __init__(self, session_id: str, reason: str):
        super().__init__(
            message=f"会话 {session_id} 错误: {reason}",
            code="SESSION",
            recoverable=True,
        )
        self.session_id = session_id
        self.reason = reason
