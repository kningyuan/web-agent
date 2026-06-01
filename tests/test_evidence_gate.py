"""测试证据校验。"""

import pytest
import asyncio
from src.quality.evidence_gate import (
    EvidenceGate, EvidenceResult, BlockReason,
)


@pytest.fixture
def evidence_gate():
    """证据校验器。"""
    return EvidenceGate(verify_enabled=True, fetch_timeout_seconds=5)


@pytest.mark.asyncio
async def test_evidence_gate_url_not_accessible(evidence_gate):
    """测试 URL 不可访问。"""
    result = await evidence_gate.verify(
        url="http://localhost:99999/nonexistent",
        expected_title="Test",
    )

    assert result.blocked is True
    assert result.block_reason in (
        BlockReason.URL_NOT_ACCESSIBLE,
        BlockReason.TIMEOUT,
    )


@pytest.mark.asyncio
async def test_evidence_gate_dry_run():
    """测试 DRY-RUN 模式。"""
    gate = EvidenceGate(verify_enabled=False)

    result = await gate.verify(
        url="http://example.com",
        expected_title="Test",
    )

    assert result.verified is False
    assert result.blocked is False
    assert "DRY-RUN" in result.detail


@pytest.mark.asyncio
async def test_fuzzy_match_exact(evidence_gate):
    """测试精确匹配。"""
    score = evidence_gate._fuzzy_match("Hello World", "Hello World")
    assert score == 1.0


@pytest.mark.asyncio
async def test_fuzzy_match_contains(evidence_gate):
    """测试包含匹配。"""
    score = evidence_gate._fuzzy_match("Hello", "Hello World")
    assert score > 0.5  # 长度比例


@pytest.mark.asyncio
async def test_fuzzy_match_partial(evidence_gate):
    """测试部分匹配。"""
    score = evidence_gate._fuzzy_match("Hello World", "World Hello")
    assert 0.3 < score < 0.7  # 部分重叠


@pytest.mark.asyncio
async def test_fuzzy_match_empty(evidence_gate):
    """测试空字符串。"""
    score = evidence_gate._fuzzy_match("", "Hello")
    assert score == 0.0

    score = evidence_gate._fuzzy_match("Hello", "")
    assert score == 0.0


@pytest.mark.asyncio
async def test_detect_antibot_normal(evidence_gate):
    """测试正常页面。"""
    score = evidence_gate._detect_antibot(
        "<html><body><article><h1>Hello</h1></article></body></html>",
        200,
    )
    assert score < 0.3


@pytest.mark.asyncio
async def test_detect_antibot_login_wall(evidence_gate):
    """测试登录墙。"""
    score = evidence_gate._detect_antibot(
        "<html><body><form action='/login'><input type='password'></form></body></html>",
        200,
    )
    assert score > 0.5


@pytest.mark.asyncio
async def test_evidence_result_to_dict(evidence_gate):
    """测试 EvidenceResult 序列化。"""
    result = EvidenceResult(
        url="http://example.com",
        verified=True,
        title_matched=True,
        expected_title="Test",
        actual_title="Test",
    )

    d = result.to_dict()
    assert d["verified"] is True
    assert d["title_matched"] is True
    assert d["block_reason"] is None
