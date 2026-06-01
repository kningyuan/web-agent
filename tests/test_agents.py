"""测试 Agent 基类。"""

import pytest
from src.agents.base_agent import (
    BaseAgent, AgentStatus, EvaluationResponse, ExecutionResponse,
    MainAgent, WorkerAgent, DeputyAgent, AgentExecutionError,
)


class DummyAgent(BaseAgent):
    """测试用 Dummy Agent。"""

    def __init__(self):
        super().__init__(agent_id="dummy", name="Dummy Agent")
        self.evaluate_called = False
        self.execute_called = False

    async def evaluate(self, task: dict) -> EvaluationResponse:
        self.evaluate_called = True
        return EvaluationResponse(
            task_id=task.get("id", ""),
            should_split=False,
            reason="dummy evaluate",
        )

    async def execute(self, task: dict) -> ExecutionResponse:
        self.execute_called = True
        return ExecutionResponse(
            task_id=task.get("id", ""),
            status="completed",
            deliverable_path="/tmp/deliverable.md",
            summary="dummy execute",
        )


@pytest.mark.asyncio
async def test_agent_evaluate():
    """测试 Agent 评估。"""
    agent = DummyAgent()
    task = {"id": "task_001", "description": "test task"}

    result = await agent.run(task, phase="evaluate")

    assert agent.evaluate_called is True
    assert agent.status == AgentStatus.COMPLETED
    assert result["phase"] == "evaluate"
    assert result["task_id"] == "task_001"


@pytest.mark.asyncio
async def test_agent_execute():
    """测试 Agent 执行。"""
    agent = DummyAgent()
    task = {"id": "task_001", "description": "test task"}

    result = await agent.run(task, phase="execute")

    assert agent.execute_called is True
    assert agent.status == AgentStatus.COMPLETED
    assert result["phase"] == "execute"
    assert result["status"] == "completed"


@pytest.mark.asyncio
async def test_agent_execution_error():
    """测试 Agent 执行错误。"""
    agent = DummyAgent()

    # 让 execute 抛出异常
    async def failing_execute(task):
        raise ValueError("test error")

    agent.execute = failing_execute

    task = {"id": "task_001"}

    with pytest.raises(AgentExecutionError) as exc_info:
        await agent.run(task, phase="execute")

    assert exc_info.value.agent_id == "dummy"
    assert exc_info.value.task_id == "task_001"
    assert "test error" in exc_info.value.reason
    assert agent.status == AgentStatus.FAILED


def test_main_agent():
    """测试 Main Agent。"""
    agent = MainAgent(workspace="workspace-main")

    assert agent.agent_id == "main"
    assert agent.name == "项目协调专家"


def test_worker_agent():
    """测试 Worker Agent。"""
    agent = WorkerAgent(
        agent_id="developer",
        name="开发工程师",
        workspace="workspace-developer",
        task_type="code-deliverable",
    )

    assert agent.agent_id == "developer"
    assert agent.task_type == "code-deliverable"


def test_deputy_agent():
    """测试 Deputy Agent。"""
    agent = DeputyAgent(workspace="workspace-deputy")

    assert agent.agent_id == "deputy"
    assert agent.name == "副协调员"
