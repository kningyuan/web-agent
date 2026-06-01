"""测试交叉审核。"""

import pytest
import asyncio
from pathlib import Path
from src.quality.cross_review import (
    CrossReviewManager, ReviewRequest, ReviewResult, ReviewStatus,
)


@pytest.fixture
def temp_project_dir(tmp_path, monkeypatch):
    """临时项目目录。"""
    projects_dir = tmp_path / "projects" / "pro_test_20260601"
    projects_dir.mkdir(parents=True)
    monkeypatch.setattr("src.core.config.PROJECTS_DIR", tmp_path / "projects")
    return projects_dir


@pytest.fixture
def cross_review_manager(temp_project_dir):
    """交叉审核管理器。"""
    return CrossReviewManager(
        project_id="pro_test_20260601",
        review_timeout_seconds=5,  # 缩短超时用于测试
        poll_interval_seconds=1,
    )


@pytest.mark.asyncio
async def test_request_review(cross_review_manager):
    """测试请求审核。"""
    request = await cross_review_manager.request_review(
        task_id="task_001",
        reviewer="tester",
        deliverable_path="/tmp/deliverable.md",
        task_summary="测试任务",
    )

    assert request.request_id is not None
    assert request.reviewer == "tester"
    assert request.task_id == "task_001"
    assert request.deadline > request.created_at


@pytest.mark.asyncio
async def test_select_reviewer(cross_review_manager):
    """测试选择审核者。"""
    # 代码交付物 → 选择 tester 或 developer
    reviewer = cross_review_manager.select_reviewer("code-deliverable", "developer")
    assert reviewer in ["tester", "main"]

    # 排除 main
    reviewer = cross_review_manager.select_reviewer("code-deliverable", "main")
    assert reviewer in ["tester", "developer"]


@pytest.mark.asyncio
async def test_resolve_conflict_pass_pass(cross_review_manager):
    """测试双通过。"""
    result = cross_review_manager.resolve_conflict(
        gate_passed=True,
        review_passed=True,
        gate_failures=[],
        review_feedback="通过",
    )

    assert result["decision"] == "pass"
    assert result["reason"] == "双通过"


@pytest.mark.asyncio
async def test_resolve_conflict_fail_fail(cross_review_manager):
    """测试双拒绝。"""
    result = cross_review_manager.resolve_conflict(
        gate_passed=False,
        review_passed=False,
        gate_failures=["缺少章节"],
        review_feedback="质量不高",
    )

    assert result["decision"] == "fail"
    assert result["reason"] == "双拒绝"


@pytest.mark.asyncio
async def test_resolve_conflict_gate_pass_review_fail(cross_review_manager):
    """测试门禁通过但审核拒绝。"""
    result = cross_review_manager.resolve_conflict(
        gate_passed=True,
        review_passed=False,
        gate_failures=[],
        review_feedback="主观质量不高",
    )

    assert result["decision"] == "arbitrate"
    assert "仲裁" in result["reason"]


@pytest.mark.asyncio
async def test_resolve_conflict_gate_fail_review_pass(cross_review_manager):
    """测试门禁拒绝但审核通过。"""
    result = cross_review_manager.resolve_conflict(
        gate_passed=False,
        review_passed=True,
        gate_failures=["缺少章节"],
        review_feedback="规则可能过时",
    )

    assert result["decision"] == "fail"
    assert "人工决策" in result["reason"]


@pytest.mark.asyncio
async def test_review_result_to_dict():
    """测试 ReviewResult 序列化。"""
    result = ReviewResult(
        request_id="req_001",
        passed=True,
        feedback="通过",
        reviewer="tester",
        status=ReviewStatus.PASSED,
        score=4.5,
        confidence=0.9,
    )

    d = result.to_dict()
    assert d["passed"] is True
    assert d["status"] == "passed"
    assert d["score"] == 4.5
