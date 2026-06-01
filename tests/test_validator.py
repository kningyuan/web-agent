"""测试 Validator。"""

import pytest
import yaml
from pathlib import Path
from src.quality.validator import Validator, ValidationResult


@pytest.fixture
def temp_template(tmp_path):
    """临时模板文件。"""
    template = {
        "templates": {
            "code-deliverable": {
                "required_sections": ["## 实现方案", "## 代码实现"],
                "required_elements": ["代码"],
                "min_length": 100,
                "output_format": "markdown",
            },
            "research-report": {
                "required_sections": ["## 摘要", "## 背景", "## 结论"],
                "required_elements": ["表格"],
                "min_length": 500,
                "output_format": "markdown",
            },
        }
    }

    template_path = tmp_path / "templates.yaml"
    template_path.write_text(yaml.dump(template))
    return str(template_path)


def test_validator_valid_content(temp_template):
    """测试有效内容验证通过。"""
    validator = Validator(temp_template)

    content = """
## 实现方案

这是一个实现方案。

```python
print("hello")
```

## 代码实现

这是代码实现部分。
"""

    result = validator.validate("code-deliverable", content)
    assert result.passed is True
    assert len(result.failures) == 0


def test_validator_missing_section(temp_template):
    """测试缺少章节。"""
    validator = Validator(temp_template)

    content = """
## 实现方案

只有这一节。

```python
print("hello")
```
"""

    result = validator.validate("code-deliverable", content)
    assert result.passed is False
    assert any("缺少章节" in f for f in result.failures)


def test_validator_missing_element(temp_template):
    """测试缺少必需元素。"""
    validator = Validator(temp_template)

    content = """
## 实现方案

没有代码块。

## 代码实现

也没有代码块。
"""

    result = validator.validate("code-deliverable", content)
    assert result.passed is False
    assert any("缺少代码块" in f for f in result.failures)


def test_validator_insufficient_length(temp_template):
    """测试字数不足。"""
    validator = Validator(temp_template)

    content = "很短"

    result = validator.validate("code-deliverable", content)
    assert result.passed is False
    assert any("字数不足" in f for f in result.failures)


def test_validator_unknown_task_type(temp_template):
    """测试未知任务类型。"""
    validator = Validator(temp_template)

    result = validator.validate("unknown-type", "content")
    assert result.passed is False
    assert any("未找到" in f for f in result.failures)


def test_validator_empty_content(temp_template):
    """测试空内容。"""
    validator = Validator(temp_template)

    result = validator.validate("code-deliverable", "")
    assert result.passed is False
    assert any("输出为空" in f for f in result.failures)


def test_validator_file_not_exists(temp_template, tmp_path):
    """测试文件不存在。"""
    validator = Validator(temp_template)

    content = """
## 实现方案

内容。

```python
print("hello")
```

## 代码实现

实现。
"""

    result = validator.validate("code-deliverable", content, deliverable_path="/nonexistent/path.md")
    assert result.passed is False
    assert any("不存在" in f for f in result.failures)
