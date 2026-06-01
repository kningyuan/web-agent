# web-agent 格式验证器

"""
确定性格式验证。零 LLM 参与。

验证内容:
  - JSON Schema 验证（如果要求 JSON 输出）
  - 必需章节验证
  - 最小字数
  - 必需元素（表格、代码块、列表）
  - 文件存在性
"""

import json
import re
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

import yaml


@dataclass
class ValidationResult:
    """验证结果。"""
    passed: bool
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Validator:
    """确定性格式验证器。"""

    def __init__(self, template_path: str):
        """
        Args:
            template_path: templates.yaml 文件路径
        """
        self.templates = self._load_templates(template_path)

    def _load_templates(self, template_path: str) -> dict:
        """加载模板文件。"""
        path = Path(template_path)
        if not path.exists():
            return {}

        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return data.get("templates", {})

    def validate(
        self,
        task_type: str,
        content: str,
        deliverable_path: Optional[str] = None,
    ) -> ValidationResult:
        """
        验证交付物。

        Args:
            task_type: 任务类型
            content: 交付物内容
            deliverable_path: 交付物文件路径（可选）

        Returns:
            ValidationResult
        """
        failures = []
        warnings = []

        template = self.templates.get(task_type)
        if not template:
            failures.append(f"未找到 task_type '{task_type}' 的模板")
            return ValidationResult(passed=False, failures=failures, warnings=warnings)

        # 1. JSON Schema 验证（如果要求 JSON 输出）
        if template.get("output_format") == "json":
            schema = template.get("json_schema")
            if schema:
                try:
                    json_content = json.loads(content)
                    self._validate_json_schema(json_content, schema)
                except json.JSONDecodeError as e:
                    failures.append(f"JSON 解析失败: {e}")
                except Exception as e:
                    failures.append(f"JSON Schema 验证失败: {e}")

        # 2. 必需章节验证
        for section in template.get("required_sections", []):
            if section not in content:
                failures.append(f"缺少章节: '{section}'")

        # 3. 最小字数
        min_length = template.get("min_length", 0)
        # 中文 + 英文单词 + 数字混合计数
        chinese_chars = len(re.findall(r'[一-鿿]', content))
        word_tokens = len(re.findall(r'[a-zA-Z0-9_]+', content))
        total_length = chinese_chars + word_tokens

        if total_length < min_length:
            failures.append(
                f"字数不足: {total_length} 字（中文 {chinese_chars} + 英文/代码 {word_tokens}），"
                f"要求至少 {min_length} 字"
            )

        # 4. 必需元素
        for element in template.get("required_elements", []):
            if element == "表格" and "|" not in content:
                failures.append("缺少表格：请在输出中包含对比表格或数据表格")
            elif element == "代码" and "```" not in content:
                failures.append("缺少代码块：请在输出中使用 ``` 包裹代码")
            elif element == "列表":
                if not re.search(r'^[*-]\s|\d+\.\s', content, re.MULTILINE):
                    failures.append("缺少列表：请在输出中使用项目符号或编号列表")

        # 5. 文件存在性
        if deliverable_path:
            if not Path(deliverable_path).exists():
                failures.append(f"交付物文件不存在: {deliverable_path}")
            elif Path(deliverable_path).stat().st_size == 0:
                failures.append(f"交付物文件为空: {deliverable_path}")
                warnings.append("文件存在但内容为空")

        # 6. 内容非空
        if not content or not content.strip():
            failures.append("输出为空")

        return ValidationResult(
            passed=len(failures) == 0,
            failures=failures,
            warnings=warnings,
        )

    def _validate_json_schema(self, data: dict, schema: dict):
        """验证 JSON Schema。"""
        # 简化版：检查必需字段
        required = schema.get("required", [])
        for field in required:
            if field not in data:
                raise ValueError(f"缺少必需字段: {field}")

        # 检查类型
        properties = schema.get("properties", {})
        for key, value in data.items():
            if key in properties:
                expected_type = properties[key].get("type")
                if expected_type == "string" and not isinstance(value, str):
                    raise ValueError(f"字段 {key} 应为字符串")
                elif expected_type == "number" and not isinstance(value, (int, float)):
                    raise ValueError(f"字段 {key} 应为数字")
                elif expected_type == "array" and not isinstance(value, list):
                    raise ValueError(f"字段 {key} 应为数组")
                elif expected_type == "object" and not isinstance(value, dict):
                    raise ValueError(f"字段 {key} 应为对象")
