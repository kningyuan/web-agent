# web-agent Trace ID 链路追踪

"""
全局 Trace ID 贯穿整个调用链。

每个项目创建时生成唯一 trace_id，所有日志、事件、质量门禁、审核都带这个 ID。
"""

import uuid
from typing import Optional


def generate_trace_id() -> str:
    """生成全局 Trace ID（UUID v4）。"""
    return str(uuid.uuid4())


def generate_project_trace_id(project_name: str) -> str:
    """生成项目级 Trace ID（包含项目名哈希）。"""
    unique_id = str(uuid.uuid4())
    return f"trc_{project_name.replace(' ', '_')}_{unique_id[:8]}"


def inject_trace_id(payload: dict, trace_id: Optional[str] = None) -> dict:
    """在 payload 中注入 trace_id。"""
    payload["trace_id"] = trace_id or generate_trace_id()
    return payload


def extract_trace_id(payload: dict) -> str:
    """从 payload 中提取 trace_id。"""
    return payload.get("trace_id", "unknown")


def merge_trace_context(parent_trace_id: str, child_payload: dict) -> dict:
    """合并父级 trace 上下文到子级 payload。"""
    child_payload["trace_id"] = parent_trace_id
    child_payload["parent_trace_id"] = parent_trace_id
    return child_payload
