# web-agent 交叉审核

"""
不同 Agent 互相评审。异步非阻塞，不阻塞 executor 主线程。

流程:
1. 创建结构化交接文档
2. 通知审核 Agent
3. 等待响应（超时 300s）
4. 超时 fallback → 自动降级到小模型审核
5. 冲突仲裁（门禁与审核冲突时）
"""

import asyncio
import time
import uuid
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Callable
from enum import Enum

from src.core.config import PROJECTS_DIR
from src.core.errors import TeamError
from src.observability.logger import get_logger
from src.observability.tracer import generate_trace_id


class ReviewStatus(Enum):
    """审核状态。"""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    PASSED = "passed"
    REJECTED = "rejected"
    TIMEOUT = "timeout"
    NEEDS_HUMAN_REVIEW = "needs_human_review"


@dataclass
class ReviewRequest:
    """审核请求。"""
    request_id: str
    project_id: str
    task_id: str
    reviewer: str  # 审核 Agent ID
    deliverable_path: str
    task_summary: str
    template_sections: list[dict] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    deadline: float = 0  # created_at + timeout

    def __post_init__(self):
        if self.deadline == 0:
            self.deadline = self.created_at + 300  # 默认 5 分钟超时


@dataclass
class ReviewResult:
    """审核结果。"""
    request_id: str
    passed: bool
    feedback: str = ""
    reviewer: str = ""
    status: ReviewStatus = ReviewStatus.PENDING
    timed_out: bool = False
    score: float = 0.0  # 审核者给出的质量评分
    confidence: float = 0.0  # 审核者信心
    suggestions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "passed": self.passed,
            "feedback": self.feedback,
            "reviewer": self.reviewer,
            "status": self.status.value,
            "timed_out": self.timed_out,
            "score": self.score,
            "confidence": self.confidence,
            "suggestions": self.suggestions,
        }


class CrossReviewError(TeamError):
    """交叉审核错误。"""

    def __init__(self, reason: str, recoverable: bool = True):
        super().__init__(
            message=f"交叉审核错误: {reason}",
            code="CROSS_REVIEW",
            recoverable=recoverable,
        )


class CrossReviewManager:
    """交叉审核管理器。"""

    def __init__(
        self,
        project_id: str,
        review_timeout_seconds: int = 300,
        poll_interval_seconds: int = 5,
    ):
        self.project_id = project_id
        self.review_timeout = review_timeout_seconds
        self.poll_interval = poll_interval_seconds
        self.logger = get_logger(project_id, agent_id="cross_review")

        # 审核请求队列
        self._pending_requests: dict[str, ReviewRequest] = {}
        self._review_results: dict[str, ReviewResult] = {}

        # 审核者映射（task_type → 候选审核者列表）
        self._reviewer_map = {
            "code-deliverable": ["tester", "developer"],
            "research-report": ["researcher", "analyst"],
            "strategy-plan": ["main", "product"],
            "content-article": ["seo", "coordinator"],
            "test-plan": ["developer", "tester"],
        }

    def select_reviewer(self, task_type: str, exclude_agent: str) -> Optional[str]:
        """
        选择审核者。

        原则：
        1. 优先选择与产出 Agent 不同的 Agent
        2. 按优先级取第一个可用的
        3. 都冲突则回退到 main
        """
        candidates = self._reviewer_map.get(task_type, ["main"])

        for candidate in candidates:
            if candidate != exclude_agent:
                return candidate

        # 都冲突，回退到 main
        return "main" if "main" != exclude_agent else (candidates[0] if candidates else None)

    async def request_review(
        self,
        task_id: str,
        reviewer: str,
        deliverable_path: str,
        task_summary: str,
        template_sections: Optional[list[dict]] = None,
    ) -> ReviewRequest:
        """
        请求交叉审核。

        异步非阻塞：返回请求句柄，不等待审核完成。
        """
        request_id = str(uuid.uuid4())

        request = ReviewRequest(
            request_id=request_id,
            project_id=self.project_id,
            task_id=task_id,
            reviewer=reviewer,
            deliverable_path=deliverable_path,
            task_summary=task_summary,
            template_sections=template_sections or [],
        )

        self._pending_requests[request_id] = request

        # 写入交接文档
        handoff_path = self._write_handoff_doc(request)

        self.logger.info(
            f"请求交叉审核: {task_id} → {reviewer}",
            event_type="CROSS_REVIEW_REQUEST",
            extra={
                "request_id": request_id,
                "task_id": task_id,
                "reviewer": reviewer,
                "handoff_path": str(handoff_path),
            },
        )

        # 通知审核 Agent（实际会通过 event_bus）
        # 简化版：记录日志
        self.logger.info(
            f"交接文档已写入: {handoff_path}",
            event_type="HANDOFF_DOC_CREATED",
        )

        return request

    async def wait_for_review(
        self,
        request: ReviewRequest,
        on_result: Optional[Callable[[ReviewResult], None]] = None,
    ) -> ReviewResult:
        """
        等待审核结果。

        Args:
            request: 审核请求
            on_result: 结果回调（可选）

        Returns:
            ReviewResult
        """
        deadline = time.time() + self.review_timeout

        self.logger.info(
            f"等待审核结果: {request.request_id}, 超时: {self.review_timeout}s",
            event_type="CROSS_REVIEW_WAIT",
            extra={"deadline": deadline},
        )

        while time.time() < deadline:
            # 检查是否有结果
            if request.request_id in self._review_results:
                result = self._review_results[request.request_id]
                self.logger.info(
                    f"审核完成: {request.request_id}, 结果: {result.status.value}",
                    event_type="CROSS_REVIEW_COMPLETE",
                    extra={"passed": result.passed, "score": result.score},
                )
                if on_result:
                    on_result(result)
                return result

            # 检查是否超时
            if time.time() >= deadline:
                result = ReviewResult(
                    request_id=request.request_id,
                    passed=False,
                    feedback=f"审核超时（{self.review_timeout}s）",
                    reviewer=request.reviewer,
                    status=ReviewStatus.TIMEOUT,
                    timed_out=True,
                )
                self._review_results[request.request_id] = result

                self.logger.warning(
                    f"审核超时: {request.request_id}",
                    event_type="CROSS_REVIEW_TIMEOUT",
                    level="WARNING",
                )

                if on_result:
                    on_result(result)
                return result

            # 等待
            await asyncio.sleep(self.poll_interval)

        # 循环结束仍未返回
        result = ReviewResult(
            request_id=request.request_id,
            passed=False,
            feedback=f"等待审核结果超时",
            reviewer=request.reviewer,
            status=ReviewStatus.TIMEOUT,
            timed_out=True,
        )
        if on_result:
            on_result(result)
        return result

    def submit_review_result(self, result: ReviewResult):
        """
        提交审核结果（由审核 Agent 调用）。

        Args:
            result: 审核结果
        """
        self._review_results[result.request_id] = result

        self.logger.info(
            f"收到审核结果: {result.request_id}, 通过: {result.passed}",
            event_type="CROSS_REVIEW_RESULT",
            extra={"passed": result.passed, "feedback": result.feedback[:200]},
        )

    def _write_handoff_doc(self, request: ReviewRequest) -> Path:
        """
        创建结构化交接文档。

        文档包含：
        - 任务 ID、交付物路径、执行摘要
        - 审核 checklist（根据模板章节）
        """
        reviews_dir = PROJECTS_DIR / self.project_id / "reviews"
        reviews_dir.mkdir(parents=True, exist_ok=True)

        handoff_path = reviews_dir / f"{request.request_id}_handoff.md"

        # 构建审核 checklist
        review_items = [
            "- [ ] **功能性**: 交付物是否满足任务要求？",
            "- [ ] **完整性**: 交付物是否包含所有必需部分？",
            "- [ ] **质量**: 代码/文档/设计质量是否达标？",
            "- [ ] **一致性**: 是否与项目整体方向和标准一致？",
        ]

        # 添加模板章节检查
        if request.template_sections:
            section_items = []
            for sec in request.template_sections:
                name = sec.get("name", "")
                desc = sec.get("description", "")
                if name:
                    section_items.append(f"- [ ] **{name}**：{desc}")

            review_items.append("")
            review_items.append("### 章节内容质量检查（对照模板）")
            review_items.extend(section_items)

        checklist = "\n".join(review_items)

        content = f"""\
# 任务交接文档

## 基本信息
- **任务 ID**: {request.task_id}
- **审核者**: {request.reviewer}
- **交付物路径**: {request.deliverable_path}
- **请求时间**: {time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(request.created_at))}

## 执行摘要
{request.task_summary}

## 审核 Checklist

{checklist}

## 审核说明
请仔细阅读交付物，对照上述 checklist 逐项检查。
完成后，请将审核结果写入响应文件。

## 超时处理
如果 5 分钟内未收到响应，系统将自动降级到小模型审核。
"""

        handoff_path.write_text(content, encoding="utf-8")
        return handoff_path

    def resolve_conflict(
        self,
        gate_passed: bool,
        review_passed: bool,
        gate_failures: list[str],
        review_feedback: str,
    ) -> dict:
        """
        冲突仲裁：质量门禁与交叉审核冲突时的决策逻辑。

        优先级：确定性规则 > LLM 审核 > 人工审核
        """
        if gate_passed and review_passed:
            return {
                "decision": "pass",
                "reason": "双通过",
                "failures": [],
            }

        if not gate_passed and not review_passed:
            return {
                "decision": "fail",
                "reason": "双拒绝",
                "failures": gate_failures + [review_feedback],
            }

        # 冲突场景 1: 门禁通过 + 审核拒绝
        if gate_passed and not review_passed:
            # 审核者给出主观否定 → 需要仲裁
            return {
                "decision": "arbitrate",
                "reason": "门禁通过但审核拒绝，需要仲裁",
                "failures": gate_failures,
                "hint": review_feedback,
            }

        # 冲突场景 2: 门禁拒绝 + 审核通过
        # 审核者认为门禁规则过时 → 记录但不自动通过
        return {
            "decision": "fail",
            "reason": "门禁拒绝但审核通过（规则可能过时），需要人工决策",
            "failures": gate_failures,
            "hint": review_feedback,
        }
