# web-agent 核心状态机

"""
进程内状态机。一个进程跑完整个生命周期，不用 sys.exit() 控制流。

状态机流程:
  INIT → TEAM_CONFIG → TASK_PLAN → ADD_TASKS → DISPATCH_LOOP → COMPLETE

每个 handler 返回 Optional[str]（新 state 或 None 终止）。
"""

import os
import sys
import time
import uuid
from pathlib import Path
from typing import Optional, Callable
from dataclasses import dataclass

from src.core.config import Config, PROJECTS_DIR
from src.core.task_store import TaskStore
from src.core.errors import TeamError, TaskPlanError, AgentNotFoundError
from src.observability.logger import get_logger, log_event
from src.observability.tracer import generate_trace_id, inject_trace_id


@dataclass
class Transition:
    """状态转移定义。"""
    from_state: str
    to_state: Optional[str]  # None 表示终止
    handler: Callable
    description: str = ""


class StateMachine:
    """进程内状态机。"""

    def __init__(self, project_id: str, config: Config):
        self.project_id = project_id
        self.config = config
        self.store = TaskStore(project_id)
        self.trace_id = generate_trace_id()
        self.logger = get_logger(project_id, trace_id=self.trace_id)

        # 状态转移表
        self.transitions: dict[str, Transition] = {
            "INIT": Transition(
                from_state="INIT",
                to_state="TEAM_CONFIG",
                handler=self._do_init,
                description="初始化项目",
            ),
            "TEAM_CONFIG": Transition(
                from_state="TEAM_CONFIG",
                to_state="TASK_PLAN",
                handler=self._do_team_config,
                description="配置团队",
            ),
            "TASK_PLAN": Transition(
                from_state="TASK_PLAN",
                to_state="ADD_TASKS",
                handler=self._do_task_plan,
                description="规划任务",
            ),
            "ADD_TASKS": Transition(
                from_state="ADD_TASKS",
                to_state="DISPATCH_LOOP",
                handler=self._do_add_tasks,
                description="添加任务",
            ),
            "DISPATCH_LOOP": Transition(
                from_state="DISPATCH_LOOP",
                to_state=None,  # 动态决定
                handler=self._do_dispatch_loop,
                description="调度循环",
            ),
            "COMPLETE": Transition(
                from_state="COMPLETE",
                to_state=None,
                handler=self._do_complete,
                description="完成",
            ),
        }

    def run(self) -> bool:
        """
        主循环：一个进程内完成所有状态转移。

        Returns:
            True 如果成功完成，False 如果失败
        """
        self.logger.info(
            f"状态机启动，项目: {self.project_id}, trace_id: {self.trace_id}",
            event_type="STATE_MACHINE_START",
        )

        while True:
            data = self.store.read()
            state = data.get("state", "INIT")
            transition = self.transitions.get(state)

            if not transition:
                self.logger.error(
                    f"未知状态: {state}",
                    event_type="STATE_MACHINE_ERROR",
                    level="ERROR",
                )
                return False

            self.logger.info(
                f"进入状态: {state} ({transition.description})",
                event_type="STATE_ENTER",
                extra={"state": state},
            )

            try:
                new_state = transition.handler(data)
            except TeamError as e:
                self.logger.error(
                    f"状态 {state} 执行失败: {e.message}",
                    event_type="STATE_ERROR",
                    level="ERROR",
                    extra={"code": e.code, "recoverable": e.recoverable},
                )
                if e.recoverable:
                    # 重试
                    self.store.set_state(state)
                    continue
                return False
            except Exception as e:
                self.logger.error(
                    f"状态 {state} 执行异常: {e}",
                    event_type="STATE_EXCEPTION",
                    level="ERROR",
                )
                return False

            if new_state is None:
                self.logger.info(
                    f"状态机终止于: {state}",
                    event_type="STATE_MACHINE_END",
                )
                return state == "COMPLETE"

            data["state"] = new_state
            data["trace_id"] = self.trace_id
            self.store.write(data)

            self.logger.info(
                f"状态转移: {state} → {new_state}",
                event_type="STATE_TRANSITION",
                extra={"from": state, "to": new_state},
            )

    # ── 状态处理器 ──────────────────────────────────────────

    def _do_init(self, data: dict) -> str:
        """初始化项目。"""
        self.store._journal_append("init", "INIT", {"trace_id": self.trace_id})

        data["trace_id"] = self.trace_id
        data["created_at"] = __import__("datetime").datetime.now().isoformat()
        data["state"] = "INIT"

        # 创建项目目录结构
        project_dir = PROJECTS_DIR / self.project_id
        project_dir.mkdir(parents=True, exist_ok=True)
        (project_dir / "deliverables").mkdir(exist_ok=True)
        (project_dir / "reviews").mkdir(exist_ok=True)

        self.logger.info(
            f"项目初始化完成: {self.project_id}",
            event_type="PROJECT_INIT",
        )

        return "TEAM_CONFIG"

    def _do_team_config(self, data: dict) -> str:
        """配置团队。通知 Main Agent 返回团队配置。"""
        # 这里实际会通知 Main Agent，等待响应
        # 简化版：直接返回默认团队配置
        team_agents = [a.agent_id for a in self.config.team.agents]

        if not team_agents:
            raise TeamError(
                message="团队配置为空",
                code="TEAM_CONFIG_EMPTY",
                recoverable=False,
            )

        data["team"] = {"agents": team_agents}
        self.store._journal_append("team_config", "TEAM_CONFIG", {"agents": team_agents})

        self.logger.info(
            f"团队配置完成: {team_agents}",
            event_type="TEAM_CONFIGURED",
            extra={"agents": team_agents},
        )

        return "TASK_PLAN"

    def _do_task_plan(self, data: dict) -> str:
        """规划任务。通知 Main Agent 返回任务规划。"""
        # 简化版：期望外部传入任务规划
        tasks = data.get("tasks", [])

        if not tasks:
            # 没有预定义任务，等待外部输入
            self.logger.info(
                "等待任务规划输入",
                event_type="TASK_PLAN_WAITING",
            )
            return "TASK_PLAN"  # 保持当前状态

        # 验证任务规划
        errors = self._validate_task_plan(tasks, data.get("team", {}).get("agents", []))
        if errors:
            raise TaskPlanError("; ".join(errors))

        data["tasks"] = tasks
        self.store._journal_append("task_plan", "TASK_PLAN", {"task_count": len(tasks)})

        self.logger.info(
            f"任务规划完成: {len(tasks)} 个任务",
            event_type="TASK_PLAN_CREATED",
            extra={"task_count": len(tasks)},
        )

        return "ADD_TASKS"

    def _do_add_tasks(self, data: dict) -> str:
        """添加任务到存储。"""
        tasks = data.get("tasks", [])
        for task in tasks:
            task.setdefault("status", "pending")
            task.setdefault("created_at", __import__("datetime").datetime.now().isoformat())
            self.store._journal_append("task_added", "ADD_TASKS", {"task_id": task.get("id")})

        self.logger.info(
            f"任务添加完成: {len(tasks)} 个",
            event_type="TASKS_ADDED",
        )

        return "DISPATCH_LOOP"

    def _do_dispatch_loop(self, data: dict) -> Optional[str]:
        """调度循环：处理所有待执行任务。"""
        tasks = data.get("tasks", [])
        pending = [t for t in tasks if t.get("status") == "pending"]

        if not pending:
            self.logger.info(
                "所有任务已完成",
                event_type="DISPATCH_COMPLETE",
            )
            return "COMPLETE"

        self.logger.info(
            f"调度 {len(pending)} 个待执行任务",
            event_type="DISPATCH_START",
            extra={"pending_count": len(pending)},
        )

        for task in pending:
            self._dispatch_task(task, data)

        # 检查是否所有任务完成
        all_completed = all(t.get("status") == "completed" for t in tasks)
        return "COMPLETE" if all_completed else "DISPATCH_LOOP"

    def _dispatch_task(self, task: dict, data: dict):
        """分派单个任务。"""
        task_id = task.get("id")
        agent_id = task.get("agent")
        task_type = task.get("task_type", "unknown")

        if not agent_id:
            self.logger.warning(
                f"任务 {task_id} 未指定 agent，跳过",
                event_type="TASK_SKIP",
            )
            self.store.update_task_status(task_id, "skipped")
            return

        # 检查 agent 是否存在
        team_agents = data.get("team", {}).get("agents", [])
        if agent_id not in team_agents:
            self.logger.error(
                f"任务 {task_id} 的 agent {agent_id} 不在团队中",
                event_type="AGENT_NOT_FOUND",
                level="ERROR",
            )
            self.store.update_task_status(task_id, "failed")
            return

        self.logger.info(
            f"分派任务: {task_id} → {agent_id}",
            event_type="TASK_DISPATCHED",
            extra={"task_id": task_id, "agent": agent_id, "task_type": task_type},
        )

        # 实际实现中，这里会通过 event_bus 通知 agent
        # 简化版：直接标记为 pending（等待外部 agent 执行）
        self.store.update_task_status(task_id, "pending")

    def _do_complete(self, data: dict) -> None:
        """完成状态。"""
        data["completed_at"] = __import__("datetime").datetime.now().isoformat()
        self.store._journal_append("complete", "COMPLETE", {})

        self.logger.info(
            f"项目完成: {self.project_id}",
            event_type="PROJECT_COMPLETE",
        )

        return None  # 终止状态机

    # ── 验证 ──────────────────────────────────────────────

    def _validate_task_plan(self, tasks: list[dict], agents: list[str]) -> list[str]:
        """验证任务规划。"""
        errors = []

        # 1. task_id 唯一性
        task_ids = [t.get("id") for t in tasks]
        duplicates = [tid for tid in task_ids if task_ids.count(tid) > 1]
        if duplicates:
            errors.append(f"重复的 task_id: {duplicates}")

        # 2. agent 在团队内
        for task in tasks:
            agent = task.get("agent")
            if agent and agent not in agents:
                errors.append(f"任务 {task.get('id')} 的 agent '{agent}' 不在团队中")

        # 3. 依赖存在
        task_ids_set = set(task_ids)
        for task in tasks:
            for dep in task.get("dependencies", []):
                if dep not in task_ids_set:
                    errors.append(f"任务 {task.get('id')} 依赖不存在的任务 {dep}")

        # 4. 无自依赖
        for task in tasks:
            if task.get("id") in task.get("dependencies", []):
                errors.append(f"任务 {task.get('id')} 不能依赖自身")

        # 5. 无循环依赖（简化版：检测直接循环）
        for task in tasks:
            for dep in task.get("dependencies", []):
                dep_task = next((t for t in tasks if t.get("id") == dep), None)
                if dep_task and task.get("id") in dep_task.get("dependencies", []):
                    errors.append(f"任务 {task.get('id')} 和 {dep} 存在循环依赖")
                    break

        return errors
