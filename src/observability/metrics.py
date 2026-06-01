# web-agent Prometheus Metrics

"""
Prometheus 指标收集。

指标包括:
  - task_count_total{status, project_id}
  - task_duration_seconds{task_type}
  - quality_gate_pass_total{layer}
  - quality_gate_fail_total{layer, reason}
  - agent_ack_latency_seconds
  - agent_restart_total{agent_id}
  - event_bus_messages_total{topic}
"""

from prometheus_client import Counter, Histogram, Gauge, start_http_server
from typing import Optional
import threading

from src.core.config import env_bool, env_int
from src.observability.logger import get_logger


# ── 任务指标 ──────────────────────────────────────────────

TASK_COUNT = Counter(
    "task_count_total",
    "Total tasks",
    ["status", "project_id"],
    namespace="web_agent",
)

TASK_DURATION = Histogram(
    "task_duration_seconds",
    "Task duration",
    ["task_type", "project_id"],
    namespace="web_agent",
    buckets=[1, 5, 10, 30, 60, 120, 300, 600, 1800, 3600],
)

TASK_QUEUE_SIZE = Gauge(
    "task_queue_size",
    "Current task queue size",
    ["status"],
    namespace="web_agent",
)


# ── 质量门禁指标 ──────────────────────────────────────────

QUALITY_GATE_PASS = Counter(
    "quality_gate_pass_total",
    "Quality gate passed",
    ["layer", "task_type", "project_id"],
    namespace="web_agent",
)

QUALITY_GATE_FAIL = Counter(
    "quality_gate_fail_total",
    "Quality gate failed",
    ["layer", "reason", "task_type", "project_id"],
    namespace="web_agent",
)

QUALITY_GATE_SCORE = Histogram(
    "quality_gate_score",
    "Quality gate score distribution",
    ["layer"],
    namespace="web_agent",
    buckets=[1, 2, 3, 4, 5],
)


# ── Agent 指标 ────────────────────────────────────────────

AGENT_ACK_LATENCY = Histogram(
    "agent_ack_latency_seconds",
    "Agent ACK latency",
    ["agent_id", "project_id"],
    namespace="web_agent",
    buckets=[1, 5, 10, 30, 60, 120, 300],
)

AGENT_RESTART_COUNT = Counter(
    "agent_restart_total",
    "Agent restart count",
    ["agent_id", "reason"],
    namespace="web_agent",
)

AGENT_STATUS = Gauge(
    "agent_status",
    "Agent current status (1=idle, 2=assigned, 3=running, 4=completed, 5=failed, 6=timeout)",
    ["agent_id", "project_id"],
    namespace="web_agent",
)

AGENT_SESSION_AGE = Gauge(
    "agent_session_age_seconds",
    "Agent session age in seconds",
    ["agent_id"],
    namespace="web_agent",
)


# ── 事件总线指标 ──────────────────────────────────────────

EVENT_BUS_MESSAGES = Counter(
    "event_bus_messages_total",
    "Event bus messages",
    ["topic", "sender"],
    namespace="web_agent",
)

EVENT_BUS_SUBSCRIBERS = Gauge(
    "event_bus_subscribers",
    "Number of subscribers per topic",
    ["topic"],
    namespace="web_agent",
)

EVENT_BUS_LATENCY = Histogram(
    "event_bus_latency_seconds",
    "Event bus message latency",
    namespace="web_agent",
    buckets=[0.001, 0.01, 0.1, 0.5, 1],
)


# ── 系统指标 ──────────────────────────────────────────────

STATE_MACHINE_TRANSITIONS = Counter(
    "state_machine_transitions_total",
    "State machine transitions",
    ["from_state", "to_state", "project_id"],
    namespace="web_agent",
)

ERROR_COUNT = Counter(
    "error_count_total",
    "Error count",
    ["code", "severity", "project_id"],
    namespace="web_agent",
)

REQUEST_LATENCY = Histogram(
    "request_latency_seconds",
    "Request latency",
    ["endpoint"],
    namespace="web_agent",
    buckets=[0.1, 0.5, 1, 2, 5, 10],
)


class MetricsManager:
    """指标管理器。"""

    def __init__(
        self,
        project_id: Optional[str] = None,
        port: int = 9090,
        enabled: Optional[bool] = None,
    ):
        self.project_id = project_id
        self.port = port or env_int("METRICS_PORT", 9090)
        self.enabled = enabled if enabled is not None else env_bool("METRICS_ENABLED", True)
        self.logger = get_logger(project_id or "system", agent_id="metrics")
        self._server_started = False
        self._lock = threading.Lock()

    def start_server(self):
        """启动 Prometheus HTTP 服务器。"""
        if not self.enabled:
            self.logger.info("Metrics 已禁用，跳过启动")
            return

        with self._lock:
            if self._server_started:
                return

            start_http_server(self.port)
            self._server_started = True
            self.logger.info(
                f"Metrics 服务器启动: http://0.0.0.0:{self.port}/metrics",
                event_type="METRICS_SERVER_START",
            )

    def record_task_start(self, task_type: str, project_id: str):
        """记录任务开始。"""
        TASK_COUNT.labels(status="pending", project_id=project_id).inc()

    def record_task_complete(self, task_type: str, project_id: str, duration: float):
        """记录任务完成。"""
        TASK_COUNT.labels(status="completed", project_id=project_id).inc()
        TASK_DURATION.labels(task_type=task_type, project_id=project_id).observe(duration)

    def record_task_failed(self, task_type: str, project_id: str):
        """记录任务失败。"""
        TASK_COUNT.labels(status="failed", project_id=project_id).inc()

    def record_quality_gate_pass(self, layer: str, task_type: str):
        """记录质量门禁通过。"""
        QUALITY_GATE_PASS.labels(
            layer=layer,
            task_type=task_type,
            project_id=self.project_id or "unknown",
        ).inc()

    def record_quality_gate_fail(
        self,
        layer: str,
        reason: str,
        task_type: str,
    ):
        """记录质量门禁失败。"""
        QUALITY_GATE_FAIL.labels(
            layer=layer,
            reason=reason[:50],  # Prometheus label 长度限制
            task_type=task_type,
            project_id=self.project_id or "unknown",
        ).inc()

    def record_agent_ack_latency(self, agent_id: str, latency: float):
        """记录 Agent ACK 延迟。"""
        AGENT_ACK_LATENCY.labels(
            agent_id=agent_id,
            project_id=self.project_id or "unknown",
        ).observe(latency)

    def record_agent_restart(self, agent_id: str, reason: str):
        """记录 Agent 重启。"""
        AGENT_RESTART_COUNT.labels(
            agent_id=agent_id,
            reason=reason[:30],
        ).inc()

    def record_error(self, code: str, severity: str = "error"):
        """记录错误。"""
        ERROR_COUNT.labels(
            code=code,
            severity=severity,
            project_id=self.project_id or "unknown",
        ).inc()

    def record_state_transition(self, from_state: str, to_state: str):
        """记录状态转移。"""
        STATE_MACHINE_TRANSITIONS.labels(
            from_state=from_state,
            to_state=to_state,
            project_id=self.project_id or "unknown",
        ).inc()

    def record_event_published(self, topic: str, sender: str):
        """记录事件发布。"""
        EVENT_BUS_MESSAGES.labels(topic=topic, sender=sender).inc()
