#!/usr/bin/env python3
"""web-agent CLI 入口。"""

import argparse
import asyncio
import sys
import os

# 添加项目根目录到路径
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from pathlib import Path
from src.core.config import Config
from src.core.state_machine import StateMachine
from src.core.signal_handler import GracefulShutdown
from src.observability.logger import get_logger


def main():
    parser = argparse.ArgumentParser(description="web-agent — 工业级 AI 团队协作框架")
    parser.add_argument("project_id", help="项目 ID")
    parser.add_argument("--config", help="配置文件路径", default=None)
    parser.add_argument("--tasks", help="任务 JSON 文件路径", default=None)
    parser.add_argument("--json-log", action="store_true", help="JSON 格式日志输出")
    parser.add_argument("--dry-run", action="store_true", help=" dry-run 模式（不实际执行）")

    args = parser.parse_args()

    # 加载配置
    config = Config.from_env()

    # 加载任务（如果提供）
    if args.tasks:
        import json
        with open(args.tasks, "r", encoding="utf-8") as f:
            tasks = json.load(f)
        # 注入到配置中（简化版）
        config.team.agents = []  # 实际应从 team.yaml 加载

    # 创建日志器
    logger = get_logger(
        args.project_id,
        json_format=args.json_log,
    )

    logger.info(
        f"web-agent 启动，项目: {args.project_id}",
        event_type="CLI_START",
        extra={"dry_run": args.dry_run},
    )

    if args.dry_run:
        logger.info("dry-run 模式，退出", event_type="DRY_RUN")
        return 0

    # 创建状态机
    sm = StateMachine(args.project_id, config)

    # 优雅退出
    def on_shutdown(signum):
        logger.info(f"收到信号 {signum}，正在关闭...", event_type="SHUTDOWN", level="WARNING")

    with GracefulShutdown(on_shutdown=on_shutdown):
        success = sm.run()

    logger.info(
        f"web-agent 退出，项目: {args.project_id}, 成功: {success}",
        event_type="CLI_END",
    )

    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
