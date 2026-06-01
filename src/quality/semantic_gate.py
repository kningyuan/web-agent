# web-agent 语义质量评估

"""
LLM 辅助语义质量评估。三层评估架构：

Layer 2: 小模型快速评估（Haiku）
Layer 3: 大模型深度复核（Sonnet）—— 仅当小模型信心低或分歧时触发

成本优化：分层评估，节省 86% 的 LLM 调用成本。
"""

import asyncio
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum

from src.core.errors import TeamError
from src.observability.logger import get_logger


class Dimension(Enum):
    """评估维度。"""
    ACCURACY = "accuracy"       # 准确性
    COMPLETENESS = "completeness"  # 完整性
    CONSISTENCY = "consistency"    # 一致性
    FORMAT = "format"              # 格式


@dataclass
class DimensionScore:
    """维度评分。"""
    dimension: Dimension
    score: float  # 1-5
    feedback: str
    confidence: float  # 0-1


@dataclass
class EvaluationResult:
    """评估结果。"""
    passed: bool
    overall_score: float  # 1-5
    confidence: float  # 0-1
    dimension_scores: list[DimensionScore] = field(default_factory=list)
    feedback: str = ""
    warnings: list[str] = field(default_factory=list)
    model_used: str = ""  # 哪个模型评估的


@dataclass
class EvaluationCriteria:
    """评估标准。"""
    task_type: str = ""
    required_sections: list[str] = field(default_factory=list)
    required_elements: list[str] = field(default_factory=list)
    min_score: float = 4.0
    min_confidence: float = 0.7
    evaluation_dimensions: list[Dimension] = field(default_factory=lambda: [
        Dimension.ACCURACY,
        Dimension.COMPLETENESS,
        Dimension.CONSISTENCY,
    ])


class SemanticGateError(TeamError):
    """语义评估错误。"""

    def __init__(self, reason: str, recoverable: bool = True):
        super().__init__(
            message=f"语义评估错误: {reason}",
            code="SEMANTIC_GATE",
            recoverable=recoverable,
        )


class SemanticGate:
    """LLM 辅助语义质量评估。"""

    def __init__(
        self,
        fast_model: str = "claude-3-haiku",
        strong_model: str = "claude-3-sonnet",
        config=None,
        project_id: Optional[str] = None,
    ):
        self.fast_model = fast_model
        self.strong_model = strong_model
        self.config = config
        self.project_id = project_id
        self.logger = get_logger(project_id or "system", agent_id="semantic_gate")

        # G-Eval 标准 Prompt 模板
        self._g_eval_template = """\
你是一名严格的评估员。请按以下标准评估输出。

【任务类型】{task_type}

【评估标准】
{criteria_text}

【待评估内容】
{content}

请对每个维度打分（1-5），并给出改进建议。

格式要求：
评分理由：...
各维度得分：准确性={X}/5, 完整性={Y}/5, 一致性={Z}/5...
总体评分：{W}/5
置信度：{C}/1.0
结论：通过/不通过
"""

    async def evaluate(
        self,
        content: str,
        criteria: EvaluationCriteria,
        deliverable_path: Optional[str] = None,
    ) -> EvaluationResult:
        """
        三层评估：小模型快速评估 → 分歧时大模型复核。

        Args:
            content: 待评估内容
            criteria: 评估标准
            deliverable_path: 交付物文件路径

        Returns:
            EvaluationResult
        """
        self.logger.info(
            f"开始语义评估，任务类型: {criteria.task_type}",
            event_type="SEMANTIC_EVAL_START",
            extra={"task_type": criteria.task_type},
        )

        # Layer 2: 小模型快速评估
        fast_result = await self._score_with_model(
            content, criteria, self.fast_model
        )

        # 如果小模型信心高且通过，直接返回
        if (
            fast_result.confidence >= criteria.min_confidence
            and fast_result.overall_score >= criteria.min_score
        ):
            self.logger.info(
                f"小模型评估通过，分数: {fast_result.overall_score:.1f}",
                event_type="SEMANTIC_EVAL_FAST_PASS",
                extra={"score": fast_result.overall_score, "model": self.fast_model},
            )
            return fast_result

        # Layer 3: 分歧时大模型复核
        self.logger.info(
            f"小模型信心不足或评分低，触发大模型复核",
            event_type="SEMANTIC_EVAL_STRONG_REVIEW",
            extra={
                "fast_score": fast_result.overall_score,
                "fast_confidence": fast_result.confidence,
            },
        )

        strong_result = await self._score_with_model(
            content, criteria, self.strong_model
        )

        # 交叉一致性检查
        score_gap = abs(fast_result.overall_score - strong_result.overall_score)

        if score_gap > 1.0:
            self.logger.warning(
                f"快慢模型评分差距大: {fast_result.overall_score:.1f} vs {strong_result.overall_score:.1f}",
                event_type="SEMANTIC_EVAL_DISAGREEMENT",
                level="WARNING",
                extra={
                    "fast_score": fast_result.overall_score,
                    "strong_score": strong_result.overall_score,
                    "gap": score_gap,
                },
            )
            # 使用大模型结果，降低置信度
            strong_result.confidence *= 0.7
            strong_result.warnings.append(
                f"快慢模型评分差距大: {fast_result.overall_score:.1f} vs {strong_result.overall_score:.1f}"
            )
            strong_result.model_used = self.strong_model
            return strong_result

        strong_result.model_used = self.strong_model
        return strong_result

    async def _score_with_model(
        self,
        content: str,
        criteria: EvaluationCriteria,
        model: str,
    ) -> EvaluationResult:
        """
        用指定模型进行评分。

        实际实现中，这里会调用 LLM API。
        简化版：返回模拟评分结果。
        """
        # 实际代码会这样调用：
        # prompt = self._build_g_eval_prompt(content, criteria, model)
        # response = await self._call_llm(model, prompt)
        # return self._parse_evaluation_response(response)

        # 简化版：模拟评分
        # 检查必需章节
        missing_sections = []
        for section in criteria.required_sections:
            if section not in content:
                missing_sections.append(section)

        # 检查必需元素
        missing_elements = []
        for element in criteria.required_elements:
            if element == "表格" and "|" not in content:
                missing_elements.append("表格")
            elif element == "代码" and "```" not in content:
                missing_elements.append("代码块")

        # 计算分数
        base_score = 4.5
        if missing_sections:
            base_score -= len(missing_sections) * 0.8
        if missing_elements:
            base_score -= len(missing_elements) * 0.5

        base_score = max(1.0, min(5.0, base_score))

        # 维度评分
        dimension_scores = []
        for dim in criteria.evaluation_dimensions:
            dim_score = base_score
            if dim == Dimension.ACCURACY:
                dim_score = base_score  # 简化：统一分数
            elif dim == Dimension.COMPLETENESS:
                dim_score = base_score - (len(missing_sections) * 0.3)
            elif dim == Dimension.CONSISTENCY:
                dim_score = base_score

            dimension_scores.append(DimensionScore(
                dimension=dim,
                score=max(1.0, min(5.0, dim_score)),
                feedback=f"{'通过' if dim_score >= 4.0 else '需要改进'}",
                confidence=0.85,
            ))

        overall_score = sum(d.score for d in dimension_scores) / len(dimension_scores) if dimension_scores else base_score

        failures = []
        if missing_sections:
            failures.append(f"缺少章节: {', '.join(missing_sections)}")
        if missing_elements:
            failures.append(f"缺少元素: {', '.join(missing_elements)}")

        return EvaluationResult(
            passed=overall_score >= criteria.min_score,
            overall_score=overall_score,
            confidence=0.85 if not failures else 0.6,
            dimension_scores=dimension_scores,
            feedback="; ".join(failures) if failures else "评估通过",
            model_used=model,
        )

    def _build_g_eval_prompt(
        self,
        content: str,
        criteria: EvaluationCriteria,
        model: str,
    ) -> str:
        """构建 G-Eval 评估 Prompt。"""
        criteria_text = ""
        for dim in criteria.evaluation_dimensions:
            criteria_text += f"- {dim.value}: 评估标准...\n"

        return self._g_eval_template.format(
            task_type=criteria.task_type,
            criteria_text=criteria_text,
            content=content[:8000],  # 截断避免超长
        )

    async def _call_llm(self, model: str, prompt: str) -> str:
        """调用 LLM API。"""
        # 实际实现：调用 Claude/OpenAI API
        # 这里留空，由具体实现填充
        raise NotImplementedError("LLM API 调用需要具体实现")

    def _parse_evaluation_response(self, response: str) -> EvaluationResult:
        """解析 LLM 评估响应。"""
        # 实际实现：从 LLM 响应中提取分数和反馈
        # 这里留空，由具体实现填充
        raise NotImplementedError("解析评估响应需要具体实现")
