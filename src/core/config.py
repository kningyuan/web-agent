# web-agent 配置加载

"""
从 config/ 加载配置，支持环境变量覆盖。
"""

import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional


BASE_DIR = Path(__file__).parent.parent.parent
CONFIG_DIR = BASE_DIR / "config"
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = DATA_DIR / "logs"
PROJECTS_DIR = DATA_DIR / "projects"
SESSIONS_DIR = DATA_DIR / "sessions"


def _load_env_file(env_path: Path) -> dict[str, str]:
    """加载 .env 文件。"""
    if not env_path.exists():
        return {}
    env_vars = {}
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env_vars[k.strip()] = v.strip()
    return env_vars


# 加载项目根目录的 .env
ENV_VARS = _load_env_file(BASE_DIR / ".env")


def env_str(key: str, default: str = "") -> str:
    """从环境变量或 .env 文件读取字符串。"""
    return os.environ.get(key) or ENV_VARS.get(key) or default


def env_int(key: str, default: int) -> int:
    """从环境变量或 .env 文件读取整数。"""
    try:
        return int(os.environ.get(key) or ENV_VARS.get(key) or str(default))
    except (ValueError, TypeError):
        return default


def env_bool(key: str, default: bool) -> bool:
    """从环境变量或 .env 文件读取布尔值。"""
    val = os.environ.get(key) or ENV_VARS.get(key)
    if val is None:
        return default
    return val.lower() in ("true", "1", "yes")


@dataclass
class AgentConfig:
    """单个 Agent 配置。"""
    agent_id: str
    name: str
    workspace: str
    model: str
    max_concurrent: int = 1
    timeout_seconds: int = 1800


@dataclass
class TeamConfig:
    """团队配置。"""
    agents: list[AgentConfig] = field(default_factory=list)
    max_concurrent_agents: int = 4
    max_spawn_depth: int = 1
    max_children_per_agent: int = 5


@dataclass
class EventBusConfig:
    """事件总线配置。"""
    socket_path: str = "/tmp/web-agent/event-bus.sock"
    heartbeat_interval_seconds: int = 10
    ack_timeout_seconds: int = 300
    max_retries: int = 3


@dataclass
class QualityGateConfig:
    """质量门禁配置。"""
    gate_fail_on_missing_standards: bool = True
    semantic_eval_enabled: bool = True
    semantic_eval_fast_model: str = "claude-3-haiku"
    semantic_eval_strong_model: str = "claude-3-sonnet"
    cross_review_timeout_seconds: int = 300
    evidence_verify_enabled: bool = True


@dataclass
class SecurityConfig:
    """安全配置。"""
    inject_guard_enabled: bool = True
    inject_guard_l1_rules_enabled: bool = True
    inject_guard_l2_model: Optional[str] = None  # 未配置时跳过 L2
    encryption_key_env: str = "OPENCLAW_KEY"
    path_whitelist_enabled: bool = True


@dataclass
class ObservabilityConfig:
    """可观测性配置。"""
    log_level: str = "INFO"
    log_json_format: bool = False
    log_max_bytes: int = 10 * 1024 * 1024  # 10MB
    log_backup_count: int = 5
    metrics_enabled: bool = True
    metrics_port: int = 9090
    alert_telegram_enabled: bool = True


@dataclass
class Config:
    """全局配置。"""
    team: TeamConfig = field(default_factory=TeamConfig)
    event_bus: EventBusConfig = field(default_factory=EventBusConfig)
    quality_gate: QualityGateConfig = field(default_factory=QualityGateConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    observability: ObservabilityConfig = field(default_factory=ObservabilityConfig)

    @classmethod
    def from_env(cls) -> "Config":
        """从环境变量加载配置。"""
        return cls(
            team=TeamConfig(
                max_concurrent_agents=env_int("MAX_CONCURRENT_AGENTS", 4),
                max_spawn_depth=env_int("MAX_SPAWN_DEPTH", 1),
                max_children_per_agent=env_int("MAX_CHILDREN_PER_AGENT", 5),
            ),
            event_bus=EventBusConfig(
                socket_path=env_str("EVENT_BUS_SOCKET", "/tmp/web-agent/event-bus.sock"),
                heartbeat_interval_seconds=env_int("HEARTBEAT_INTERVAL", 10),
                ack_timeout_seconds=env_int("ACK_TIMEOUT", 300),
                max_retries=env_int("MAX_RETRIES", 3),
            ),
            quality_gate=QualityGateConfig(
                gate_fail_on_missing_standards=env_bool("GATE_FAIL_ON_MISSING_STANDARDS", True),
                semantic_eval_enabled=env_bool("SEMANTIC_EVAL_ENABLED", True),
                cross_review_timeout_seconds=env_int("CROSS_REVIEW_TIMEOUT", 300),
            ),
            security=SecurityConfig(
                inject_guard_enabled=env_bool("INJECT_GUARD_ENABLED", True),
                encryption_key_env=env_str("ENCRYPTION_KEY_ENV", "OPENCLAW_KEY"),
            ),
            observability=ObservabilityConfig(
                log_level=env_str("LOG_LEVEL", "INFO"),
                log_json_format=env_bool("LOG_JSON_FORMAT", False),
                log_max_bytes=env_int("LOG_MAX_BYTES", 10 * 1024 * 1024),
                log_backup_count=env_int("LOG_BACKUP_COUNT", 5),
                metrics_enabled=env_bool("METRICS_ENABLED", True),
                alert_telegram_enabled=env_bool("ALERT_TELEGRAM_ENABLED", True),
            ),
        )
