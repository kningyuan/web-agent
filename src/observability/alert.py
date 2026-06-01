# web-agent 告警系统

"""
多渠道告警系统。

当前支持:
  - Telegram Bot 通知
  - 控制台告警

告警事件:
  - task_failed
  - quality_gate_failed
  - agent_timeout
  - agent_stuck
  - agent_restart
  - system_error
"""

import os
import json
import time
import urllib.request
import urllib.error
from dataclasses import dataclass, field
from typing import Optional, list
from enum import Enum

from src.core.errors import TeamError
from src.observability.logger import get_logger


class AlertSeverity(Enum):
    """告警严重程度。"""
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class AlertType(Enum):
    """告警类型。"""
    TASK_FAILED = "task_failed"
    TASK_TIMEOUT = "task_timeout"
    QUALITY_GATE_FAILED = "quality_gate_failed"
    AGENT_TIMEOUT = "agent_timeout"
    AGENT_STUCK = "agent_stuck"
    AGENT_RESTART = "agent_restart"
    SYSTEM_ERROR = "system_error"
    EVENT_BUS_ERROR = "event_bus_error"
    SECURITY_VIOLATION = "security_violation"


@dataclass
class Alert:
    """告警。"""
    alert_id: str
    alert_type: AlertType
    severity: AlertSeverity
    title: str
    message: str
    project_id: str = ""
    task_id: str = ""
    agent_id: str = ""
    timestamp: float = field(default_factory=time.time)
    extra: dict = field(default_factory=dict)

    def to_telegram_message(self) -> str:
        """转换为 Telegram 消息格式。"""
        emoji_map = {
            AlertSeverity.INFO: "ℹ️",
            AlertSeverity.WARNING: "⚠️",
            AlertSeverity.ERROR: "❌",
            AlertSeverity.CRITICAL: "🚨",
        }

        emoji = emoji_map.get(self.severity, "⚠️")
        lines = [
            f"{emoji} *{self.alert_type.value}*",
            f"",
            f"*项目*: `{self.project_id}`",
        ]

        if self.task_id:
            lines.append(f"*任务*: `{self.task_id}`")
        if self.agent_id:
            lines.append(f"*Agent*: `{self.agent_id}`")

        lines.append(f"*详情*: {self.message}")

        if self.extra:
            lines.append("")
            lines.append("*附加信息*:")
            for k, v in self.extra.items():
                lines.append(f"  • {k}: `{v}`")

        return "\n".join(lines)


class AlertError(TeamError):
    """告警错误。"""

    def __init__(self, reason: str):
        super().__init__(
            message=f"告警错误: {reason}",
            code="ALERT",
            recoverable=True,
        )


class AlertManager:
    """告警管理器。"""

    def __init__(
        self,
        telegram_bot_token: Optional[str] = None,
        telegram_chat_id: Optional[str] = None,
        telegram_enabled: Optional[bool] = None,
        project_id: Optional[str] = None,
    ):
        self.telegram_bot_token = telegram_bot_token
        self.telegram_chat_id = telegram_chat_id
        self.telegram_enabled = telegram_enabled if telegram_enabled is not None else os.environ.get("ALERT_TELEGRAM_ENABLED", "1") == "1"
        self.project_id = project_id
        self.logger = get_logger(project_id or "system", agent_id="alert")

        self._alert_history: list[Alert] = []
        self._max_history = 100

    def send_alert(
        self,
        alert_type: AlertType,
        title: str,
        message: str,
        severity: AlertSeverity = AlertSeverity.WARNING,
        project_id: Optional[str] = None,
        task_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        extra: Optional[dict] = None,
    ) -> Alert:
        """
        发送告警。

        Args:
            alert_type: 告警类型
            title: 标题
            message: 消息
            severity: 严重程度
            project_id: 项目 ID
            task_id: 任务 ID
            agent_id: Agent ID
            extra: 附加信息

        Returns:
            Alert
        """
        import uuid

        alert = Alert(
            alert_id=str(uuid.uuid4()),
            alert_type=alert_type,
            severity=severity,
            title=title,
            message=message,
            project_id=project_id or self.project_id or "",
            task_id=task_id or "",
            agent_id=agent_id or "",
            extra=extra or {},
        )

        # 记录到历史
        self._alert_history.append(alert)
        if len(self._alert_history) > self._max_history:
            self._alert_history = self._alert_history[-self._max_history:]

        # 发送 Telegram 通知
        if self.telegram_enabled and self.telegram_bot_token and self.telegram_chat_id:
            self._send_telegram(alert)

        # 控制台输出
        self._log_alert(alert)

        return alert

    def _send_telegram(self, alert: Alert):
        """发送 Telegram 通知。"""
        if not self.telegram_bot_token or not self.telegram_chat_id:
            return

        message = alert.to_telegram_message()

        url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"

        data = json.dumps({
            "chat_id": self.telegram_chat_id,
            "text": message,
            "parse_mode": "Markdown",
        }).encode("utf-8")

        headers = {"Content-Type": "application/json"}

        try:
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                if not result.get("ok"):
                    self.logger.warning(
                        f"Telegram 发送失败: {result}",
                        event_type="ALERT_TELEGRAM_FAIL",
                        level="WARNING",
                    )
        except urllib.error.HTTPError as e:
            self.logger.warning(
                f"Telegram HTTP 错误: {e.code} {e.reason}",
                event_type="ALERT_TELEGRAM_HTTP_ERROR",
                level="WARNING",
            )
        except Exception as e:
            self.logger.warning(
                f"Telegram 发送异常: {e}",
                event_type="ALERT_TELEGRAM_ERROR",
                level="WARNING",
            )

    def _log_alert(self, alert: Alert):
        """记录告警到日志。"""
        log_level = "WARNING" if alert.severity in (AlertSeverity.WARNING, AlertSeverity.ERROR, AlertSeverity.CRITICAL) else "INFO"

        self.logger.log(
            log_level,
            f"[{alert.alert_type.value}] {alert.title}: {alert.message}",
            extra={
                "alert_id": alert.alert_id,
                "severity": alert.severity.value,
                "project_id": alert.project_id,
                "task_id": alert.task_id,
                "agent_id": alert.agent_id,
            },
            event_type=f"ALERT_{alert.alert_type.value.upper()}",
        )

    def get_alert_history(self, limit: int = 20) -> list[Alert]:
        """获取告警历史。"""
        return self._alert_history[-limit:]

    def clear_history(self):
        """清空告警历史。"""
        self._alert_history.clear()
