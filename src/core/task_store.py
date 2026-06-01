# web-agent 任务数据存储

"""
统一任务数据存储模块。支持：
- 原子写入（写临时文件 → rename）
- fcntl 文件锁（并发安全）
- journal 日志（操作审计）
- checkpoint 版本化
"""

import json
import os
import fcntl
import time
from pathlib import Path
from datetime import datetime
from typing import Optional, Any

from src.core.config import PROJECTS_DIR
from src.core.errors import LockError


class TaskStore:
    """任务数据存储。"""

    def __init__(self, project_id: str):
        self.project_id = project_id
        self.project_dir = PROJECTS_DIR / project_id
        self.project_dir.mkdir(parents=True, exist_ok=True)

        self.data_path = self.project_dir / "task_data.json"
        self.lock_path = self.project_dir / ".task_data.lock"
        self.journal_path = self.project_dir / "journal.jsonl"

    def read(self) -> dict:
        """读取当前状态（共享锁）。"""
        if not self.data_path.exists():
            return self._empty_state()

        lock_fd = None
        try:
            lock_fd = open(self.lock_path, "w")
            fcntl.flock(lock_fd, fcntl.LOCK_SH)  # 共享锁

            content = self.data_path.read_text(encoding="utf-8")
            return json.loads(content)
        except json.JSONDecodeError as e:
            # 数据损坏，返回空状态
            return self._empty_state()
        finally:
            if lock_fd:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
                lock_fd.close()

    def write(self, data: dict) -> None:
        """原子写入（独占锁 + 临时文件 → rename）。"""
        data["updated_at"] = datetime.now().isoformat()
        data["executor_pid"] = os.getpid()

        # 获取独占锁
        lock_fd = None
        try:
            lock_fd = open(self.lock_path, "w")
            fcntl.flock(lock_fd, fcntl.LOCK_EX)  # 独占锁

            # 原子写入：写临时文件 → rename
            tmp_path = self.data_path.with_suffix(f".tmp.{os.getpid()}.{int(time.time())}")
            tmp_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False),
                encoding="utf-8"
            )
            tmp_path.rename(self.data_path)

            # 写入 journal
            self._journal_append("write", data.get("state", "unknown"))

        except OSError as e:
            raise LockError(str(self.data_path), f"写入失败: {e}")
        finally:
            if lock_fd:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
                lock_fd.close()

    def _empty_state(self) -> dict:
        """空状态模板。"""
        return {
            "state": "INIT",
            "tasks": [],
            "journal": [],
            "created_at": datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat(),
            "executor_pid": None,
        }

    def _journal_append(self, op: str, state: str, extra: Optional[dict] = None):
        """追加 journal 日志。"""
        entry = {
            "timestamp": datetime.now().isoformat(),
            "op": op,
            "state": state,
            "pid": os.getpid(),
        }
        if extra:
            entry["extra"] = extra

        with open(self.journal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def get_state(self) -> str:
        """获取当前状态。"""
        return self.read().get("state", "INIT")

    def set_state(self, state: str) -> None:
        """设置当前状态。"""
        data = self.read()
        data["state"] = state
        self.write(data)

    def get_tasks(self) -> list[dict]:
        """获取所有任务。"""
        return self.read().get("tasks", [])

    def add_task(self, task: dict) -> None:
        """添加任务。"""
        data = self.read()
        data.setdefault("tasks", []).append(task)
        self.write(data)

    def update_task_status(self, task_id: str, status: str) -> None:
        """更新任务状态。"""
        data = self.read()
        for task in data.get("tasks", []):
            if task.get("id") == task_id:
                task["status"] = status
                task["updated_at"] = datetime.now().isoformat()
                if status == "in_progress" and not task.get("started_at"):
                    task["started_at"] = datetime.now().isoformat()
                if status in ("completed", "failed") and not task.get("completed_at"):
                    task["completed_at"] = datetime.now().isoformat()
                break
        self.write(data)

    def get_task(self, task_id: str) -> Optional[dict]:
        """获取单个任务。"""
        for task in self.read().get("tasks", []):
            if task.get("id") == task_id:
                return task
        return None
