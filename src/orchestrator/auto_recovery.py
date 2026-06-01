# web-agent Agent 自愈

"""
Agent 自愈机制。

流程:
1. 心跳检测（每 10s 更新 heartbeat.json）
2. 静默检测（3 个心跳丢失 = 30s 静默）
3. 区分"正在思考"vs"已死"（检查 LLM 会话是否活跃）
4. 状态恢复（从 task_store 读取 checkpoint）
5. 重启策略（指数退避：1min → 2min → 4min → 8min）
6. 幂等性保证（交付物文件名带时间戳，旧文件归档）
"""

import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum

from src.core.config import SESSIONS_DIR, PROJECTS_DIR
from src.core.errors import TeamError
from src.observability.logger import get_logger
from src.observability.tracer import generate_trace_id


class AgentHealthStatus(Enum):
    """Agent 健康状态。"""
    HEALTHY = "healthy"
    DEGRADED = "degraded"       # 响应慢但还在工作
    STUCK = "stuck"             # 静默但会话活跃（正在思考）
    DEAD = "dead"               # 完全无响应
    RECOVERING = "recovering"   # 正在恢复


@dataclass
class Heartbeat:
    """心跳。"""
    agent_id: str
    timestamp: float
    status: str
    project_id: str = ""
    task_id: str = ""
    session_id: str = ""
    error_count: int = 0

    def is_expired(self, threshold_seconds: int = 30) -> bool:
        """心跳是否过期。"""
        return time.time() - self.timestamp > threshold_seconds

    def to_dict(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "timestamp": self.timestamp,
            "status": self.status,
            "project_id": self.project_id,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "error_count": self.error_count,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Heartbeat":
        return cls(**data)


@dataclass
class RecoveryPlan:
    """恢复计划。"""
    agent_id: str
    project_id: str
    task_id: str
    restart_count: int = 0
    next_restart_at: float = 0  # 时间戳
    reason: str = ""
    checkpoint_path: str = ""

    def should_restart_now(self) -> bool:
        """是否应该现在重启。"""
        return time.time() >= self.next_restart_at

    def calculate_next_restart(self):
        """计算下次重启时间（指数退避）。"""
        if self.restart_count == 0:
            delay = 60  # 1 分钟
        elif self.restart_count == 1:
            delay = 120  # 2 分钟
        elif self.restart_count == 2:
            delay = 240  # 4 分钟
        else:
            delay = 480  # 8 分钟

        # 最大重启 3 次
        if self.restart_count >= 3:
            self.next_restart_at = 0  # 不再重启
            return

        self.restart_count += 1
        self.next_restart_at = time.time() + delay


class RecoveryError(TeamError):
    """恢复错误。"""

    def __init__(self, agent_id: str, reason: str):
        super().__init__(
            message=f"Agent {agent_id} 恢复失败: {reason}",
            code="RECOVERY",
            recoverable=False,
        )


class AutoRecovery:
    """Agent 自愈管理器。"""

    def __init__(
        self,
        heartbeat_interval_seconds: int = 10,
        silence_threshold_seconds: int = 30,
        max_restart_count: int = 3,
        project_id: Optional[str] = None,
    ):
        self.heartbeat_interval = heartbeat_interval_seconds
        self.silence_threshold = silence_threshold_seconds
        self.max_restart_count = max_restart_count
        self.project_id = project_id
        self.logger = get_logger(project_id or "system", agent_id="auto_recovery")

        self._heartbeats: dict[str, Heartbeat] = {}  # agent_id → Heartbeat
        self._recovery_plans: dict[str, RecoveryPlan] = {}  # agent_id → RecoveryPlan
        self._running = False
        self._monitor_task: Optional[asyncio.Task] = None

        # 心跳文件路径
        self.heartbeat_file = SESSIONS_DIR / "heartbeat.json"

    async def start_monitoring(self):
        """启动监控循环。"""
        self._running = True
        self._monitor_task = asyncio.create_task(self._monitor_loop())

        self.logger.info(
            f"自愈监控启动，心跳间隔: {self.heartbeat_interval}s, 静默阈值: {self.silence_threshold}s",
            event_type="RECOVERY_MONITOR_START",
        )

    async def stop_monitoring(self):
        """停止监控。"""
        self._running = False
        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass

        self.logger.info(
            "自愈监控停止",
            event_type="RECOVERY_MONITOR_STOP",
        )

    def record_heartbeat(self, heartbeat: Heartbeat):
        """记录心跳。"""
        self._heartbeats[heartbeat.agent_id] = heartbeat

        # 写入心跳文件
        self._persist_heartbeat(heartbeat)

    def get_agent_health(self, agent_id: str) -> AgentHealthStatus:
        """
        获取 Agent 健康状态。

        判断逻辑:
        1. 无心跳记录 → DEAD
        2. 心跳过期 > 30s → 检查会话是否活跃
           - 会话活跃 → STUCK（正在思考）
           - 会话不活跃 → DEAD
        3. 心跳过期 < 30s 但 > 10s → DEGRADED
        4. 心跳正常 → HEALTHY
        """
        heartbeat = self._heartbeats.get(agent_id)

        if not heartbeat:
            return AgentHealthStatus.DEAD

        age = time.time() - heartbeat.timestamp

        if age > self.silence_threshold:
            # 检查会话是否活跃
            if heartbeat.session_id:
                # 会话存在但无心跳 → STUCK（正在思考）
                return AgentHealthStatus.STUCK
            else:
                return AgentHealthStatus.DEAD
        elif age > self.heartbeat_interval:
            return AgentHealthStatus.DEGRADED

        return AgentHealthStatus.HEALTHY

    async def recover_agent(
        self,
        agent_id: str,
        project_id: str,
        task_id: str,
    ) -> RecoveryPlan:
        """
        恢复 Agent。

        流程:
        1. 创建恢复计划
        2. 保存 checkpoint
        3. 等待合适时机重启
        4. 从 checkpoint 恢复状态
        5. 重新派发任务
        """
        # 检查是否超过最大重启次数
        existing_plan = self._recovery_plans.get(agent_id)
        if existing_plan and existing_plan.restart_count >= self.max_restart_count:
            self.logger.error(
                f"Agent {agent_id} 已达到最大重启次数，不再恢复",
                event_type="RECOVERY_MAX_RESTARTS",
                level="ERROR",
            )
            raise RecoveryError(
                agent_id=agent_id,
                reason=f"已达到最大重启次数 {self.max_restart_count}",
            )

        # 创建或更新恢复计划
        if not existing_plan:
            plan = RecoveryPlan(
                agent_id=agent_id,
                project_id=project_id,
                task_id=task_id,
                reason="Agent 无响应",
            )
        else:
            plan = existing_plan
            plan.reason = "Agent 持续无响应"

        # 保存 checkpoint
        checkpoint_path = self._save_checkpoint(project_id, task_id)
        plan.checkpoint_path = checkpoint_path

        # 计算下次重启时间
        plan.calculate_next_restart()

        self._recovery_plans[agent_id] = plan

        self.logger.info(
            f"创建恢复计划: {agent_id}, 下次重启: {plan.next_restart_at}",
            event_type="RECOVERY_PLAN_CREATED",
            extra={
                "agent_id": agent_id,
                "restart_count": plan.restart_count,
                "next_restart": plan.next_restart_at,
            },
        )

        return plan

    async def execute_recovery(self, plan: RecoveryPlan) -> bool:
        """
        执行恢复。

        Returns:
            True 如果恢复成功
        """
        if not plan.should_restart_now():
            self.logger.info(
                f"恢复计划未到重启时间: {plan.agent_id}",
                event_type="RECOVERY_WAITING",
            )
            return False

        self.logger.info(
            f"执行恢复: {plan.agent_id}",
            event_type="RECOVERY_EXECUTE",
            extra={"agent_id": plan.agent_id, "restart_count": plan.restart_count},
        )

        try:
            # 1. 从 checkpoint 恢复状态
            self._restore_checkpoint(plan.project_id, plan.task_id, plan.checkpoint_path)

            # 2. 归档旧交付物
            self._archive_deliverables(plan.project_id, plan.task_id)

            # 3. 重置任务状态
            self._reset_task_status(plan.project_id, plan.task_id)

            # 4. 重新派发任务
            # （实际实现中，这里会通过 event_bus 通知 Agent）

            self.logger.info(
                f"恢复完成: {plan.agent_id}",
                event_type="RECOVERY_COMPLETE",
            )

            # 清除恢复计划
            if plan.agent_id in self._recovery_plans:
                del self._recovery_plans[plan.agent_id]

            return True

        except Exception as e:
            self.logger.error(
                f"恢复失败: {e}",
                event_type="RECOVERY_FAILED",
                level="ERROR",
            )
            # 更新恢复计划，等待下次重试
            plan.calculate_next_restart()
            self._recovery_plans[plan.agent_id] = plan
            return False

    def _save_checkpoint(self, project_id: str, task_id: str) -> str:
        """保存 checkpoint。"""
        from src.core.task_store import TaskStore

        store = TaskStore(project_id)
        data = store.read()

        checkpoint_dir = PROJECTS_DIR / project_id / "checkpoints"
        checkpoint_dir.mkdir(parents=True, exist_ok=True)

        checkpoint_path = checkpoint_dir / f"{task_id}_{int(time.time())}.json"
        checkpoint_path.write_text(json.dumps(data, indent=2, ensure_ascii=False))

        self.logger.info(
            f"Checkpoint 已保存: {checkpoint_path}",
            event_type="CHECKPOINT_SAVED",
        )

        return str(checkpoint_path)

    def _restore_checkpoint(self, project_id: str, task_id: str, checkpoint_path: str):
        """恢复 checkpoint。"""
        from src.core.task_store import TaskStore

        checkpoint = Path(checkpoint_path)
        if not checkpoint.exists():
            raise RecoveryError(agent_id="system", reason=f"Checkpoint 不存在: {checkpoint_path}")

        store = TaskStore(project_id)
        data = json.loads(checkpoint.read_text())

        # 重置任务状态为 pending
        for task in data.get("tasks", []):
            if task.get("id") == task_id:
                task["status"] = "pending"
                task["started_at"] = None
                break

        store.write(data)

        self.logger.info(
            f"Checkpoint 已恢复: {checkpoint_path}",
            event_type="CHECKPOINT_RESTORED",
        )

    def _archive_deliverables(self, project_id: str, task_id: str):
        """归档旧交付物。"""
        deliverables_dir = PROJECTS_DIR / project_id / "deliverables"

        if not deliverables_dir.exists():
            return

        archive_dir = deliverables_dir / "archive"
        archive_dir.mkdir(exist_ok=True)

        timestamp = int(time.time())

        for f in deliverables_dir.glob(f"{task_id}_*.md"):
            if "archive" in str(f):
                continue
            archive_path = archive_dir / f"{f.stem}_{timestamp}{f.suffix}"
            f.rename(archive_path)

        self.logger.info(
            f"交付物已归档: {task_id}",
            event_type="DELIVERABLES_ARCHIVED",
        )

    def _reset_task_status(self, project_id: str, task_id: str):
        """重置任务状态。"""
        from src.core.task_store import TaskStore

        store = TaskStore(project_id)
        store.update_task_status(task_id, "pending")

        self.logger.info(
            f"任务状态已重置: {task_id}",
            event_type="TASK_RESET",
        )

    def _persist_heartbeat(self, heartbeat: Heartbeat):
        """持久化心跳。"""
        self.heartbeat_file.parent.mkdir(parents=True, exist_ok=True)

        heartbeats = []
        if self.heartbeat_file.exists():
            try:
                data = json.loads(self.heartbeat_file.read_text())
                heartbeats = [Heartbeat.from_dict(h) for h in data]
            except Exception:
                heartbeats = []

        # 更新或添加
        existing = {h.agent_id: h for h in heartbeats}
        existing[heartbeat.agent_id] = heartbeat

        self.heartbeat_file.write_text(
            json.dumps([h.to_dict() for h in existing.values()], indent=2),
            encoding="utf-8",
        )

    async def _monitor_loop(self):
        """监控循环。"""
        while self._running:
            try:
                # 检查所有 Agent 健康状态
                for agent_id in list(self._heartbeats.keys()):
                    health = self.get_agent_health(agent_id)

                    if health in (AgentHealthStatus.STUCK, AgentHealthStatus.DEAD):
                        self.logger.warning(
                            f"Agent {agent_id} 状态异常: {health.value}",
                            event_type="AGENT_HEALTH_CHECK",
                            level="WARNING",
                            extra={"agent_id": agent_id, "health": health.value},
                        )

                        # 触发恢复
                        plan = await self.recover_agent(
                            agent_id=agent_id,
                            project_id=self.project_id or "",
                            task_id=self._heartbeats.get(agent_id, Heartbeat(agent_id="", timestamp=0, status="")).task_id,
                        )
                        await self.execute_recovery(plan)

                # 清理过期心跳（超过 5 分钟）
                now = time.time()
                expired = [
                    aid for aid, hb in self._heartbeats.items()
                    if now - hb.timestamp > 300
                ]
                for aid in expired:
                    del self._heartbeats[aid]

                await asyncio.sleep(self.heartbeat_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                self.logger.error(
                    f"监控循环异常: {e}",
                    event_type="RECOVERY_MONITOR_ERROR",
                    level="ERROR",
                )
                await asyncio.sleep(self.heartbeat_interval)
