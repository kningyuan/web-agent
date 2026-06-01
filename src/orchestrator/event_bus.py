# web-agent 事件总线

"""
基于 Unix Socket 的事件总线。

架构:
                    ┌─────────────────────────────────┐
                    │      Event Bus (Unix Socket)     │
                    │   /tmp/web-agent/event-bus.sock  │
                    │                                  │
                    │  Topics: agent.*, system.*, task.*│
                    └──────────┬───┬───┬───┬───┬───────┘
                               │   │   │   │   │
                    ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐
                    │Main  │ │Worker│ │Deputy│ │Monitor│
                    │Agent │ │Agent │ │Agent │ │       │
                    └──────┘ └──────┘ └──────┘ └──────┘

消息协议:
{
  "msg_id": "uuid",
  "timestamp": 1717200000000,
  "topic": "task.dispatched",
  "sender": "main_agent",
  "receiver": null,
  "type": "task_dispatch",
  "payload": {...},
  "trace_id": "uuid",
  "ack_required": true
}
"""

import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from typing import Callable, Optional, Any
from dataclasses import dataclass, field, asdict

from src.core.config import EventBusConfig
from src.core.errors import EventBusError
from src.observability.logger import get_logger


@dataclass
class EventMessage:
    """事件消息。"""
    msg_id: str
    timestamp: float
    topic: str
    sender: str
    receiver: Optional[str]
    type: str
    payload: dict
    trace_id: Optional[str] = None
    ack_required: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "EventMessage":
        return cls(**data)


@dataclass
class Subscription:
    """订阅。"""
    topic: str
    handler: Callable
    subscriber_id: str


class EventBus:
    """基于 Unix Socket 的事件总线。"""

    def __init__(
        self,
        config: Optional[EventBusConfig] = None,
        project_id: Optional[str] = None,
    ):
        self.config = config or EventBusConfig()
        self.project_id = project_id
        self.logger = get_logger(project_id or "system", agent_id="event_bus") if project_id else get_logger("system", agent_id="event_bus")

        self._server = None
        self._subscribers: dict[str, list[Subscription]] = {}
        self._clients: dict[str, asyncio.StreamWriter] = {}  # subscriber_id → writer
        self._running = False

    async def start(self):
        """启动事件总线服务器。"""
        socket_path = self.config.socket_path
        socket_dir = Path(socket_path).parent

        # 清理残留 socket 文件
        if os.path.exists(socket_path):
            os.unlink(socket_path)

        socket_dir.mkdir(parents=True, exist_ok=True)

        self._server = await asyncio.start_unix_server(
            self._handle_client, socket_path
        )
        self._running = True

        self.logger.info(
            f"事件总线启动: {socket_path}",
            event_type="EVENT_BUS_START",
        )

        # 设置 socket 权限
        os.chmod(socket_path, 0o660)

    async def stop(self):
        """停止事件总线服务器。"""
        self._running = False

        if self._server:
            self._server.close()
            await self._server.wait_closed()

        if os.path.exists(self.config.socket_path):
            os.unlink(self.config.socket_path)

        self.logger.info(
            "事件总线停止",
            event_type="EVENT_BUS_STOP",
        )

    def subscribe(self, topic: str, handler: Callable, subscriber_id: Optional[str] = None) -> str:
        """
        订阅事件。

        Args:
            topic: 主题（支持通配符，如 "task.*"）
            handler: 处理函数 async def handler(msg: EventMessage)
            subscriber_id: 订阅者 ID（可选）

        Returns:
            subscriber_id
        """
        if subscriber_id is None:
            subscriber_id = str(uuid.uuid4())

        subscription = Subscription(
            topic=topic,
            handler=handler,
            subscriber_id=subscriber_id,
        )

        self._subscribers.setdefault(topic, []).append(subscription)

        self.logger.info(
            f"订阅事件: {topic}",
            event_type="SUBSCRIBE",
            extra={"subscriber_id": subscriber_id, "topic": topic},
        )

        return subscriber_id

    def unsubscribe(self, subscriber_id: str):
        """取消订阅。"""
        for topic, subscriptions in self._subscribers.items():
            self._subscribers[topic] = [
                s for s in subscriptions if s.subscriber_id != subscriber_id
            ]

        self.logger.info(
            f"取消订阅: {subscriber_id}",
            event_type="UNSUBSCRIBE",
        )

    async def publish(self, topic: str, payload: dict, sender: str = "system", receiver: Optional[str] = None) -> EventMessage:
        """
        发布事件。

        Args:
            topic: 主题
            payload: 载荷
            sender: 发送者
            receiver: 接收者（可选，None 表示广播）

        Returns:
            发布的事件消息
        """
        msg = EventMessage(
            msg_id=str(uuid.uuid4()),
            timestamp=time.time(),
            topic=topic,
            sender=sender,
            receiver=receiver,
            type=topic.split(".")[-1],
            payload=payload,
            trace_id=payload.get("trace_id"),
            ack_required=True,
        )

        # 通知所有匹配的订阅者
        matched = 0
        for pattern, subscriptions in self._subscribers.items():
            if self._match_topic(topic, pattern):
                for sub in subscriptions:
                    # 如果是定向消息且不是给这个订阅者的，跳过
                    if receiver and receiver != sub.subscriber_id:
                        continue

                    try:
                        await sub.handler(msg)
                        matched += 1
                    except Exception as e:
                        self.logger.error(
                            f"事件处理失败: {e}",
                            event_type="EVENT_HANDLER_ERROR",
                            level="ERROR",
                            extra={"subscriber_id": sub.subscriber_id, "error": str(e)},
                        )

        self.logger.info(
            f"发布事件: {topic}",
            event_type="PUBLISH",
            extra={"msg_id": msg.msg_id, "topic": topic, "matched": matched},
        )

        return msg

    def _match_topic(self, topic: str, pattern: str) -> bool:
        """检查主题是否匹配模式。"""
        if pattern.endswith("*"):
            prefix = pattern[:-1]
            return topic.startswith(prefix)
        return topic == pattern

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        """处理客户端连接。"""
        peer = writer.get_extra_info("peername") or "unknown"
        self.logger.info(f"客户端连接: {peer}", event_type="CLIENT_CONNECT")

        try:
            while self._running:
                data = await reader.read(65536)
                if not data:
                    break

                # 解析消息
                try:
                    msg_dict = json.loads(data.decode("utf-8"))
                    msg = EventMessage.from_dict(msg_dict)

                    # 路由到对应订阅者
                    for pattern, subscriptions in self._subscribers.items():
                        if self._match_topic(msg.topic, pattern):
                            for sub in subscriptions:
                                try:
                                    await sub.handler(msg)
                                except Exception as e:
                                    self.logger.error(
                                        f"事件处理失败: {e}",
                                        event_type="EVENT_HANDLER_ERROR",
                                        level="ERROR",
                                    )
                except json.JSONDecodeError as e:
                    self.logger.error(
                        f"消息解析失败: {e}",
                        event_type="MESSAGE_PARSE_ERROR",
                        level="ERROR",
                    )

        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.logger.error(
                f"客户端处理异常: {e}",
                event_type="CLIENT_ERROR",
                level="ERROR",
            )
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

            self.logger.info(f"客户端断开: {peer}", event_type="CLIENT_DISCONNECT")


class EventBusClient:
    """事件总线客户端（用于 Agent 连接事件总线）。"""

    def __init__(self, socket_path: str, agent_id: str):
        self.socket_path = socket_path
        self.agent_id = agent_id
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._running = False

    async def connect(self):
        """连接到事件总线。"""
        self._reader, self._writer = await asyncio.open_unix_connection(self.socket_path)
        self._running = True

    async def publish(self, topic: str, payload: dict):
        """发布事件。"""
        if not self._writer:
            raise EventBusError("未连接到事件总线")

        msg = EventMessage(
            msg_id=str(uuid.uuid4()),
            timestamp=time.time(),
            topic=topic,
            sender=self.agent_id,
            receiver=None,
            type=topic.split(".")[-1],
            payload=payload,
        )

        self._writer.write(json.dumps(msg.to_dict()).encode("utf-8"))
        await self._writer.drain()

    async def subscribe(self, topic: str, handler: Callable):
        """订阅事件（本地回调，不通过 socket）。"""
        # 客户端订阅是在本地注册的，实际消息通过 socket 接收
        pass

    async def receive_loop(self, handler: Callable[[EventMessage], Any]):
        """接收消息循环。"""
        if not self._reader:
            return

        while self._running:
            try:
                data = await self._reader.read(65536)
                if not data:
                    break

                msg_dict = json.loads(data.decode("utf-8"))
                msg = EventMessage.from_dict(msg_dict)
                await handler(msg)
            except json.JSONDecodeError:
                pass
            except asyncio.CancelledError:
                break

    async def disconnect(self):
        """断开连接。"""
        self._running = False
        if self._writer:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass
