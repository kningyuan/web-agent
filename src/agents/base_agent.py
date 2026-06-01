# web-agent Agent 基类

"""
Agent 抽象基类。所有 Agent 继承此基类。

响应格式约定:
  evaluate 响应:
  {
    "phase": "evaluate",
    "task_id": "task_001",
    "should_split": false,
    "reason": "...",
    "sub_tasks": []
  }

  execute 响应:
  {
    "phase": "execute",
    "task_id": "task_001",
    "status": "completed",
    "deliverable_path": "/path/to/deliverable.md",
    "summary": "...",
    "notes": "..."
  }
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from typing import Optional, Any
from enum import Enum

from src.core.errors import TeamError


class AgentStatus(Enum):
    """Agent 状态。"""
    IDLE = "idle"
    ASSIGNED = "assigned"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timed_out"


@dataclass
class EvaluationResponse:
    """评估响应。"""
    phase: str = "evaluate"
    task_id: str = ""
    should_split: bool = False
    reason: str = ""
    sub_tasks: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExecutionResponse:
    """执行响应。"""
    phase: str = "execute"
    task_id: str = ""
    status: str = "completed"
    deliverable_path: str = ""
    summary: str = ""
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class BaseAgent(ABC):
    """Agent 抽象基类。"""

    def __init__(self, agent_id: str, name: str = "", workspace: str = ""):
        self.agent_id = agent_id
        self.name = name or agent_id
        self.workspace = workspace
        self.status = AgentStatus.IDLE
        self._current_task: Optional[dict] = None

    @abstractmethod
    async def evaluate(self, task: dict) -> EvaluationResponse:
        """
        评估任务。

        Args:
            task: 任务定义

        Returns:
            EvaluationResponse
        """
        pass

    @abstractmethod
    async def execute(self, task: dict) -> ExecutionResponse:
        """
        执行任务。

        Args:
            task: 任务定义

        Returns:
            ExecutionResponse
        """
        pass

    async def run(self, task: dict, phase: str = "execute") -> dict:
        """
        统一入口。

        Args:
            task: 任务定义
            phase: "evaluate" 或 "execute"

        Returns:
            响应字典
        """
        self.status = AgentStatus.RUNNING
        self._current_task = task

        try:
            if phase == "evaluate":
                result = await self.evaluate(task)
            elif phase == "execute":
                result = await self.execute(task)
            else:
                raise ValueError(f"未知 phase: {phase}")

            self.status = AgentStatus.COMPLETED
            return result.to_dict()

        except Exception as e:
            self.status = AgentStatus.FAILED
            raise AgentExecutionError(
                agent_id=self.agent_id,
                task_id=task.get("id", "unknown"),
                reason=str(e),
            )
        finally:
            self._current_task = None
            self.status = AgentStatus.IDLE

    @property
    def is_available(self) -> bool:
        """Agent 是否可用。"""
        return self.status in (AgentStatus.IDLE, AgentStatus.COMPLETED)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(agent_id={self.agent_id}, status={self.status.value})"


class AgentExecutionError(TeamError):
    """Agent 执行错误。"""

    def __init__(self, agent_id: str, task_id: str, reason: str):
        super().__init__(
            message=f"Agent {agent_id} 执行任务 {task_id} 失败: {reason}",
            code="AGENT_EXECUTION",
            recoverable=True,
        )
        self.agent_id = agent_id
        self.task_id = task_id
        self.reason = reason


class MainAgent(BaseAgent):
    """Main Agent — 项目协调专家。"""

    def __init__(self, workspace: str = ""):
        super().__init__(
            agent_id="main",
            name="项目协调专家",
            workspace=workspace,
        )

    async def evaluate(self, task: dict) -> EvaluationResponse:
        """Main Agent 的评估：主要是任务拆分决策。"""
        # 实际实现中，这里会调用 LLM
        # 简化版：返回默认评估
        return EvaluationResponse(
            task_id=task.get("id", ""),
            should_split=False,
            reason="任务单一，无需拆分",
        )

    async def execute(self, task: dict) -> ExecutionResponse:
        """Main Agent 的执行：团队配置、任务规划。"""
        # 实际实现中，这里会调用 LLM
        # 简化版：返回默认执行
        return ExecutionResponse(
            task_id=task.get("id", ""),
            status="completed",
            deliverable_path="",
            summary=f"Main Agent 处理任务: {task.get('id')}",
        )


class WorkerAgent(BaseAgent):
    """Worker Agent — 执行者。"""

    def __init__(
        self,
        agent_id: str,
        name: str = "",
        workspace: str = "",
        task_type: str = "code-deliverable",
    ):
        super().__init__(agent_id=agent_id, name=name, workspace=workspace)
        self.task_type = task_type

    async def evaluate(self, task: dict) -> EvaluationResponse:
        """Worker Agent 的评估：任务可行性评估。"""
        return EvaluationResponse(
            task_id=task.get("id", ""),
            should_split=False,
            reason="任务可执行",
        )

    async def execute(self, task: dict) -> ExecutionResponse:
        """Worker Agent 的执行：按模板生成内容。"""
        # 实际实现中，这里会调用 LLM 生成内容
        # 简化版：返回占位响应
        return ExecutionResponse(
            task_id=task.get("id", ""),
            status="completed",
            deliverable_path="",
            summary=f"Worker {self.agent_id} 完成任务: {task.get('id')}",
        )


class DeputyAgent(BaseAgent):
    """Deputy Agent — 副协调员 + 自愈监控。"""

    def __init__(self, workspace: str = ""):
        super().__init__(
            agent_id="deputy",
            name="副协调员",
            workspace=workspace,
        )

    async def evaluate(self, task: dict) -> EvaluationResponse:
        """Deputy Agent 的评估：周期评审。"""
        return EvaluationResponse(
            task_id=task.get("id", ""),
            should_split=False,
            reason="周期评审通过",
        )

    async def execute(self, task: dict) -> ExecutionResponse:
        """Deputy Agent 的执行：监控 + 自愈。"""
        return ExecutionResponse(
            task_id=task.get("id", ""),
            status="completed",
            deliverable_path="",
            summary=f"Deputy 完成监控任务: {task.get('id')}",
        )
