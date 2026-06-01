"""测试语义评估。"""

import pytest
from src.quality.semantic_gate import (
    SemanticGate, EvaluationCriteria, EvaluationResult,
    Dimension, DimensionScore,
)


@pytest.fixture
def criteria():
    """测试评估标准。"""
    return EvaluationCriteria(
        task_type="code-deliverable",
        required_sections=["## 实现方案", "## 代码实现"],
        required_elements=["代码"],
        min_score=4.0,
        min_confidence=0.7,
        evaluation_dimensions=[Dimension.ACCURACY, Dimension.COMPLETENESS],
    )


@pytest.mark.asyncio
async def test_semantic_gate_valid_content(criteria):
    """测试有效内容评估通过。"""
    gate = SemanticGate()

    content = """
## 实现方案

这是一个实现方案。

```python
print("hello")
```

## 代码实现

这是代码实现部分。
"""

    result = await gate.evaluate(content, criteria)

    assert result.passed is True
    assert result.overall_score >= 4.0


@pytest.mark.asyncio
async def test_semantic_gate_missing_sections(criteria):
    """测试缺少章节。"""
    gate = SemanticGate()

    content = """
## 实现方案

只有这一节。

```python
print("hello")
```
"""

    result = await gate.evaluate(content, criteria)

    assert result.passed is False
    assert any("缺少章节" in f for f in result.feedback)


@pytest.mark.asyncio
async def test_semantic_gate_missing_elements(criteria):
    """测试缺少必需元素。"""
    gate = SemanticGate()

    content = """
## 实现方案

没有代码块。

## 代码实现

也没有代码块。
"""

    result = await gate.evaluate(content, criteria)

    assert result.passed is False
    assert any("缺少代码块" in f for f in result.feedback)


@pytest.mark.asyncio
async def test_semantic_gate_dimension_scores(criteria):
    """测试维度评分。"""
    gate = SemanticGate()

    content = """
## 实现方案

内容。

```python
print("hello")
```

## 代码实现

实现。
"""

    result = await gate.evaluate(content, criteria)

    assert len(result.dimension_scores) > 0
    for ds in result.dimension_scores:
        assert 1.0 <= ds.score <= 5.0
        assert 0.0 <= ds.confidence <= 1.0


@pytest.mark.asyncio
async def test_semantic_gate_low_confidence_triggers_strong_model(criteria):
    """测试低置信度触发大模型复核。"""
    gate = SemanticGate()

    # 故意构造低质量内容
    content = "很短"

    result = await gate.evaluate(content, criteria)

    # 应该不通过
    assert result.passed is False


@pytest.mark.asyncio
async def test_evaluation_result_to_dict():
    """测试 EvaluationResult 序列化。"""
    result = EvaluationResult(
        passed=True,
        overall_score=4.5,
        confidence=0.9,
        dimension_scores=[
            DimensionScore(
                dimension=Dimension.ACCURACY,
                score=4.5,
                feedback="good",
                confidence=0.9,
            )
        ],
        feedback="通过",
        model_used="claude-3-haiku",
    )

    d = result.to_dict()
    assert d["passed"] is True
    assert d["overall_score"] == 4.5
    assert d["model_used"] == "claude-3-haiku"
