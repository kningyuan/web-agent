# web-agent 结构化日志

"""
结构化日志系统。支持：
- RotatingFileHandler（日志轮转）
- JSON 格式输出
- 按项目隔离日志文件
- 扩展字段（project_id, trace_id, agent_id, event_type）
"""

import logging
import os
import json
import threading
from pathlib import Path
from datetime import datetime
from typing import Optional

from src.core.config import LOGS_DIR, env_str


class JSONFormatter(logging.Formatter):
    """JSON 格式日志输出。"""

    def format(self, record: logging.LogRecord) -> str:
        log_entry = {
            "timestamp": datetime.fromtimestamp(record.created).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        # 扩展字段
        for field in ["project_id", "trace_id", "agent_id", "event_type", "skill_name"]:
            if hasattr(record, field):
                log_entry[field] = getattr(record, field)

        # 异常信息
        if record.exc_info and record.exc_info[0] is not None:
            log_entry["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_entry, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """文本格式日志输出（默认）。"""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created).strftime("%Y-%m-%dT%H:%M:%S")
        level = record.levelname
        name = record.name

        # 扩展字段
        extra_parts = []
        for field in ["project_id", "trace_id", "agent_id", "event_type"]:
            if hasattr(record, field):
                extra_parts.append(f"{field}={getattr(record, field)}")
        extra_str = f" [{' '.join(extra_parts)}]" if extra_parts else ""

        msg = record.getMessage()
        if record.exc_info and record.exc_info[0] is not None:
            msg += "\n" + self.formatException(record.exc_info)

        return f"[{ts}] [{level}] [{name}]{extra_str} {msg}"


# 日志器缓存（线程安全）
_logger_cache: dict[str, logging.Logger] = {}
_cache_lock = threading.Lock()


def get_logger(
    project_id: str,
    trace_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    json_format: Optional[bool] = None,
) -> logging.Logger:
    """
    获取项目专用的日志器。

    Args:
        project_id: 项目 ID
        trace_id: 链路追踪 ID
        agent_id: Agent ID
        json_format: 是否使用 JSON 格式（None 则从配置读取）

    Returns:
        logging.Logger: 配置好的日志器
    """
    cache_key = f"{project_id}:{agent_id or 'main'}"

    with _cache_lock:
        if cache_key in _logger_cache:
            return _logger_cache[cache_key]

    # 创建日志器
    logger_name = f"web-agent.{project_id}.{agent_id or 'main'}"
    logger = logging.getLogger(logger_name)

    # 避免重复添加 handler
    if logger.handlers:
        with _cache_lock:
            _logger_cache[cache_key] = logger
        return logger

    # 日志级别
    level_str = json_format if json_format is not None else env_str("LOG_LEVEL", "INFO")
    logger.setLevel(getattr(logging, level_str.upper(), logging.INFO))

    # 日志目录
    log_dir = LOGS_DIR / project_id
    if agent_id:
        log_dir = log_dir / agent_id
    log_dir.mkdir(parents=True, exist_ok=True)

    # RotatingFileHandler
    log_file = log_dir / "agent.log"
    max_bytes = int(env_str("LOG_MAX_BYTES", "10485760"))  # 10MB 默认
    backup_count = int(env_str("LOG_BACKUP_COUNT", "5"))

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(
        JSONFormatter() if (json_format or env_str("LOG_JSON_FORMAT") == "1") else TextFormatter()
    )
    logger.addHandler(file_handler)

    # 控制台输出（仅 WARNING 及以上）
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(TextFormatter())
    console_handler.setLevel(logging.WARNING)
    logger.addHandler(console_handler)

    with _cache_lock:
        _logger_cache[cache_key] = logger

    return logger


def log_event(
    logger: logging.Logger,
    event_type: str,
    message: str,
    level: str = "INFO",
    **extra,
):
    """
    记录结构化事件日志。

    Args:
        logger: 日志器
        event_type: 事件类型（如 "DISPATCH_START", "TASK_COMPLETED"）
        message: 消息
        level: 日志级别
        **extra: 扩展字段（project_id, trace_id, agent_id 等）
    """
    log_method = getattr(logger, level.lower(), logger.info)
    extra["event_type"] = event_type

    # 使用 extra 参数传递扩展字段
    log_method(f"[{event_type}] {message}", extra=extra)
