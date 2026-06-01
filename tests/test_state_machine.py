"""测试状态机。"""

import pytest
from src.core.state_machine import StateMachine, Transition
from src.core.config import Config, TeamConfig, AgentConfig
from src.core.task_store import TaskStore
from src.core.errors import TaskPlanError


@pytest.fixture
def temp_project_dir(tmp_path, monkeypatch):
    """临时项目目录。"""
    projects_dir = tmp_path / "projects" / "pro_test_20260601"
    projects_dir.mkdir(parents=True)
    monkeypatch.setattr("src.core.config.PROJECTS_DIR", tmp_path / "projects")
    return projects_dir


@pytest.fixture
def config():
    """测试配置。"""
    return Config(
        team=TeamConfig(
            agents=[
                AgentConfig(agent_id="main", name="Main", workspace="workspace-main", model="test"),
                AgentConfig(agent_id="developer", name="Developer", workspace="workspace-dev", model="test"),
            ],
        ),
    )


def test_state_machine_init(temp_project_dir, config):
    """测试 INIT 状态。"""
    sm = StateMachine("pro_test_20260601", config)
    result = sm.run()

    # INIT 后会进入 TEAM_CONFIG
    data = sm.store.read()
    assert data["state"] == "TEAM_CONFIG"
    assert "trace_id" in data


def test_state_machine_team_config(temp_project_dir, config):
    """测试 TEAM_CONFIG 状态。"""
    sm = StateMachine("pro_test_20260601", config)

    # 手动设置状态为 TEAM_CONFIG
    sm.store.write({"state": "TEAM_CONFIG", "tasks": []})

    # 执行 TEAM_CONFIG 处理器
    data = sm.store.read()
    new_state = sm._do_team_config(data)

    assert new_state == "TASK_PLAN"
    assert "team" in sm.store.read()


def test_state_machine_task_plan_validation(temp_project_dir, config):
    """测试任务规划验证。"""
    sm = StateMachine("pro_test_20260601", config)

    # 有效任务
    tasks = [
        {"id": "task_001", "agent": "main", "dependencies": []},
        {"id": "task_002", "agent": "developer", "dependencies": ["task_001"]},
    ]
    errors = sm._validate_task_plan(tasks, ["main", "developer"])
    assert len(errors) == 0

    # 无效：agent 不在团队中
    tasks = [
        {"id": "task_001", "agent": "unknown_agent", "dependencies": []},
    ]
    errors = sm._validate_task_plan(tasks, ["main"])
    assert len(errors) == 1
    assert "unknown_agent" in errors[0]

    # 无效：循环依赖
    tasks = [
        {"id": "task_001", "agent": "main", "dependencies": ["task_002"]},
        {"id": "task_002", "agent": "developer", "dependencies": ["task_001"]},
    ]
    errors = sm._validate_task_plan(tasks, ["main", "developer"])
    assert len(errors) >= 1
    assert any("循环依赖" in e for e in errors)

    # 无效：依赖不存在
    tasks = [
        {"id": "task_001", "agent": "main", "dependencies": ["task_999"]},
    ]
    errors = sm._validate_task_plan(tasks, ["main"])
    assert len(errors) == 1
    assert "task_999" in errors[0]


def test_state_machine_dispatch_loop(temp_project_dir, config):
    """测试 DISPATCH_LOOP 状态。"""
    sm = StateMachine("pro_test_20260601", config)

    # 设置已完成的任务
    data = {
        "state": "DISPATCH_LOOP",
        "tasks": [
            {"id": "task_001", "status": "completed"},
            {"id": "task_002", "status": "completed"},
        ],
        "team": {"agents": ["main", "developer"]},
    }
    sm.store.write(data)

    new_state = sm._do_dispatch_loop(data)
    assert new_state == "COMPLETE"

    # 有待执行任务
    data = {
        "state": "DISPATCH_LOOP",
        "tasks": [
            {"id": "task_001", "status": "pending"},
        ],
        "team": {"agents": ["main", "developer"]},
    }
    new_state = sm._do_dispatch_loop(data)
    assert new_state == "DISPATCH_LOOP"  # 还有待执行任务


def test_task_store_atomic_write(temp_project_dir, config):
    """测试任务存储原子写入。"""
    store = TaskStore("pro_test_20260601")

    # 写入数据
    store.write({"state": "INIT", "tasks": []})

    # 读取验证
    data = store.read()
    assert data["state"] == "INIT"

    # 更新状态
    store.set_state("TEAM_CONFIG")
    data = store.read()
    assert data["state"] == "TEAM_CONFIG"


def test_task_store_journal(temp_project_dir, config):
    """测试 journal 日志。"""
    store = TaskStore("pro_test_20260601")

    store.write({"state": "INIT", "tasks": []})
    store._journal_append("test_op", "INIT", {"key": "value"})

    journal_path = store.journal_path
    assert journal_path.exists()

    content = journal_path.read_text()
    assert "test_op" in content
    assert "value" in content
