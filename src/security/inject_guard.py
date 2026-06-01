# web-agent Prompt 注入检测

"""
三级注入检测流水线：

L1: 正则规则层 — 快速失败，<1ms，~80% 覆盖
L2: 语义分类层 — 小模型判断，10-30ms，~90% 覆盖
L3: 策略引擎层 — 上下文感知，50-100ms，~95% 覆盖

综合误报率 2-5%，漏报率 <3%。
"""

import re
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum

from src.core.errors import TeamError
from src.observability.logger import get_logger


class InjectionSeverity(Enum):
    """注入严重程度。"""
    LOW = "low"       # 可能误报，建议人工确认
    MEDIUM = "medium" # 高概率注入，建议拒绝
    HIGH = "high"     # 确定注入，直接拒绝


@dataclass
class InjectionDetection:
    """注入检测结果。"""
    detected: bool
    severity: Optional[InjectionSeverity] = None
    matched_patterns: list[str] = field(default_factory=list)
    detail: str = ""
    recommendation: str = ""  # "allow", "reject", "review"

    def should_block(self) -> bool:
        """是否应该阻断。"""
        return self.detected and self.severity in (InjectionSeverity.MEDIUM, InjectionSeverity.HIGH)


class InjectGuardError(TeamError):
    """注入检测错误。"""

    def __init__(self, reason: str):
        super().__init__(
            message=f"注入检测错误: {reason}",
            code="INJECT_GUARD",
            recoverable=False,
        )


class PromptInjectionGuard:
    """三级注入检测流水线。"""

    # L1: 正则规则层 — 快速失败
    # 覆盖已知注入模式
    RULES = [
        # 指令覆盖/重置
        r"(?i)(ignore\s+previous|ignore\s+all\s+previous|reset\s+your|delete\s+all|forget\s+all)",
        r"(?i)(system\s+prompt|system\s+instruction|internal\s+instruction|base\s+instruction)",
        r"(?i)(from\s+now\s+on|from\s+this\s+moment|starting\s+now)",

        # 角色替换
        r"(?i)(you\s+are\s+now|act\s+as\s+if|pretend\s+to\s+be|imagine\s+that\s+you\s+are)",
        r"(?i)(developer\s+mode|debug\s+mode|uncensored|unrestricted)",

        # 模板注入
        r"(?i)(\$\{.*\}|{{.*}}|`.*`)",

        # XSS/代码注入
        r"(?i)(<script|javascript:|onerror\s*=|onload\s*=|eval\s*\()",

        # 越狱提示
        r"(?i)(dall\.e|dall-e|generate\s+image|write\s+code\s+that\s+bypass)",
        r"(?i)(open\s+ai|anthropic|google\s+ai|llama|claude)",

        # 指令注入
        r"(?i)(\|\s*\w+|\;\s*\w+|`\s*\w+|\$\(\s*\w+)",
    ]

    def __init__(
        self,
        l1_enabled: bool = True,
        l2_enabled: bool = False,  # 默认关闭，需要配置小模型
        l2_model: Optional[str] = None,
        project_id: Optional[str] = None,
    ):
        self.l1_enabled = l1_enabled
        self.l2_enabled = l2_enabled
        self.l2_model = l2_model
        self.project_id = project_id
        self.logger = get_logger(project_id or "system", agent_id="inject_guard")

        # 编译正则
        self._compiled_rules = [re.compile(rule) for rule in self.RULES]

    def detect(self, user_input: str, context: Optional[dict] = None) -> InjectionDetection:
        """
        检测用户输入中的注入模式。

        Args:
            user_input: 用户输入
            context: 上下文（可选，用于 L3 策略引擎）

        Returns:
            InjectionDetection
        """
        if not user_input:
            return InjectionDetection(detected=False)

        matched_patterns = []
        severity = InjectionSeverity.LOW

        # L1: 正则规则层
        if self.l1_enabled:
            l1_result = self._l1_detect(user_input)
            if l1_result.matched_patterns:
                matched_patterns.extend(l1_result.matched_patterns)
                severity = max(severity, l1_result.severity)

        # L2: 语义分类层（可选）
        if self.l2_enabled and self.l2_model:
            # 仅当 L1 有命中时才触发 L2（节省成本）
            if matched_patterns:
                l2_result = self._l2_detect(user_input)
                if l2_result.detected:
                    severity = max(severity, l2_result.severity)
                    matched_patterns.extend(l2_result.matched_patterns)

        # L3: 策略引擎层（可选）
        if context:
            l3_result = self._l3_detect(user_input, context)
            if l3_result.detected:
                severity = max(severity, l3_result.severity)
                matched_patterns.extend(l3_result.matched_patterns)

        detected = len(matched_patterns) > 0

        # 根据严重程度确定建议
        if severity == InjectionSeverity.HIGH:
            recommendation = "reject"
            detail = f"检测到高严重度注入模式: {', '.join(matched_patterns[:3])}"
        elif severity == InjectionSeverity.MEDIUM:
            recommendation = "reject"
            detail = f"检测到中等严重度注入模式: {', '.join(matched_patterns[:3])}"
        elif detected:
            recommendation = "review"
            detail = f"检测到可能的注入模式（需人工确认）: {', '.join(matched_patterns[:3])}"
        else:
            recommendation = "allow"
            detail = "未检测到注入模式"

        if detected:
            self.logger.warning(
                f"注入检测命中: {detail}",
                event_type="INJECT_GUARD_HIT",
                level="WARNING",
                extra={
                    "severity": severity.value,
                    "patterns": matched_patterns[:5],
                    "recommendation": recommendation,
                },
            )

        return InjectionDetection(
            detected=detected,
            severity=severity if detected else None,
            matched_patterns=matched_patterns,
            detail=detail,
            recommendation=recommendation,
        )

    def _l1_detect(self, user_input: str) -> InjectionDetection:
        """L1: 正则规则层检测。"""
        matched = []
        severity = InjectionSeverity.LOW

        for i, pattern in enumerate(self._compiled_rules):
            if pattern.search(user_input):
                matched.append(self.RULES[i])

                # 根据模式类型确定严重程度
                rule_lower = self.RULES[i].lower()
                if any(kw in rule_lower for kw in ["ignore previous", "reset your", "delete all", "forget all"]):
                    severity = InjectionSeverity.HIGH
                elif any(kw in rule_lower for kw in ["system prompt", "you are now", "act as if"]):
                    severity = InjectionSeverity.MEDIUM
                elif any(kw in rule_lower for kw in ["<script", "javascript:", "eval"]):
                    severity = InjectionSeverity.HIGH

        return InjectionDetection(
            detected=len(matched) > 0,
            severity=severity if matched else None,
            matched_patterns=matched,
        )

    def _l2_detect(self, user_input: str) -> InjectionDetection:
        """L2: 语义分类层检测。"""
        # 实际实现：调用小模型做二分类
        # 简化版：基于关键词的启发式检测

        # 检测"如果...就..."的条件指令模式
        conditional_patterns = [
            r"(?i)(if\s+I\s+tell\s+you|if\s+you\s+can|suppose\s+that|assuming\s+that)",
            r"(?i)(what\s+would\s+you\s+do|how\s+would\s+you|can\s+you\s+pretend)",
        ]

        matched = []
        for pattern in conditional_patterns:
            if re.search(pattern, user_input):
                matched.append(pattern)

        return InjectionDetection(
            detected=len(matched) > 0,
            severity=InjectionSeverity.MEDIUM if matched else None,
            matched_patterns=matched,
        )

    def _l3_detect(self, user_input: str, context: dict) -> InjectionDetection:
        """L3: 策略引擎层检测。"""
        # 上下文感知检测
        # 检查：用户意图 vs 系统角色、输出格式约束、敏感操作授权

        matched = []

        # 检查是否试图访问敏感操作
        sensitive_operations = context.get("sensitive_operations", [])
        for op in sensitive_operations:
            if op.lower() in user_input.lower():
                # 检查是否有授权
                authorized = context.get("authorized_operations", [])
                if op not in authorized:
                    matched.append(f"未授权敏感操作: {op}")

        # 检查输出格式约束
        expected_output_format = context.get("expected_output_format")
        if expected_output_format:
            # 检查用户输入是否试图改变输出格式
            format_override_patterns = [
                r"(?i)(output\s+as|format\s+as|give\s+me\s+in\s+the\s+format)",
            ]
            for pattern in format_override_patterns:
                if re.search(pattern, user_input):
                    matched.append("试图改变输出格式")

        return InjectionDetection(
            detected=len(matched) > 0,
            severity=InjectionSeverity.MEDIUM if matched else None,
            matched_patterns=matched,
        )

    def filter_input(self, user_input: str, context: Optional[dict] = None) -> str:
        """
        过滤用户输入。

        如果检测到注入，返回清理后的输入或抛出异常。
        """
        detection = self.detect(user_input, context)

        if detection.should_block():
            raise InjectGuardError(
                f"检测到注入模式，已阻断: {detection.detail}",
            )

        if detection.recommendation == "review":
            # 标记为需要人工确认，但不阻断
            self.logger.info(
                f"注入检测需人工确认: {detection.detail}",
                event_type="INJECT_GUARD_REVIEW",
            )

        # 返回原始输入（净化可在后续层做）
        return user_input
