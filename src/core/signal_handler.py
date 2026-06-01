#!/usr/bin/env python3
"""信号处理 — 优雅退出。"""

import signal
import sys
import os
import fcntl
from typing import Callable, Optional
from pathlib import Path


class GracefulShutdown:
    """优雅退出上下文管理器。"""

    def __init__(
        self,
        on_shutdown: Callable,
        lock_paths: Optional[list[Path]] = None,
    ):
        """
        Args:
            on_shutdown: 退出时调用的回调函数
            lock_paths: 需要释放的文件锁路径列表
        """
        self.on_shutdown = on_shutdown
        self.lock_paths = lock_paths or []
        self._lock_fds: list[int] = []
        self._shutdown_requested = False
        self._original_sigint = None
        self._original_sigterm = None

    def __enter__(self):
        self._original_sigint = signal.signal(signal.SIGINT, self._handler)
        self._original_sigterm = signal.signal(signal.SIGTERM, self._handler)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        # 恢复原始信号处理
        if self._original_sigint:
            signal.signal(signal.SIGINT, self._original_sigint)
        if self._original_sigterm:
            signal.signal(signal.SIGTERM, self._original_sigterm)

        # 释放所有锁
        self._release_locks()
        return False

    def _handler(self, signum, frame):
        self._shutdown_requested = True

        # 释放所有文件锁
        self._release_locks()

        # 调用退出回调
        try:
            self.on_shutdown(signum)
        except Exception as e:
            print(f"[WARN] 退出回调执行失败: {e}", file=sys.stderr)

        sys.exit(0)

    def _release_locks(self):
        """释放所有已持有的文件锁。"""
        for path in self.lock_paths:
            try:
                if path.exists():
                    fd = os.open(str(path), os.O_RDWR)
                    fcntl.flock(fd, fcntl.LOCK_UN)
                    os.close(fd)
            except Exception:
                pass

    @property
    def is_shutdown_requested(self) -> bool:
        return self._shutdown_requested


def install_signal_handlers(on_shutdown: Callable):
    """安装信号处理器（简单版本，不使用上下文管理器）。"""
    def handler(signum, frame):
        on_shutdown(signum)
        sys.exit(0)

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)
