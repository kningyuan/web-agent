# web-agent 动作证据校验

"""
真实访问验证动作证据。

验证内容:
  - HEAD 预检（快速判断 URL 是否可访问）
  - URL 真实访问核对标题
  - 反爬/登录墙检测
  - 证据链完整性记录
"""

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Optional
from pathlib import Path
from enum import Enum

import aiohttp

from src.core.errors import TeamError
from src.observability.logger import get_logger


class BlockReason(Enum):
    """阻断原因。"""
    URL_NOT_ACCESSIBLE = "url_not_accessible"
    LOGIN_WALL = "login_wall"
    ANTI_BOT = "anti_bot"
    CAPTCHA = "captcha"
    TITLE_MISMATCH = "title_mismatch"
    TIMEOUT = "timeout"


@dataclass
class EvidenceResult:
    """证据验证结果。"""
    url: str
    verified: bool = False
    blocked: bool = False
    block_reason: Optional[BlockReason] = None
    title_matched: bool = False
    expected_title: str = ""
    actual_title: str = ""
    detail: str = ""
    screenshot_path: Optional[str] = None
    chain: list[dict] = field(default_factory=list)
    fetched_at: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "verified": self.verified,
            "blocked": self.blocked,
            "block_reason": self.block_reason.value if self.block_reason else None,
            "title_matched": self.title_matched,
            "expected_title": self.expected_title,
            "actual_title": self.actual_title,
            "detail": self.detail,
            "screenshot_path": self.screenshot_path,
            "chain": self.chain,
            "fetched_at": self.fetched_at,
        }


class EvidenceGateError(TeamError):
    """证据校验错误。"""

    def __init__(self, reason: str, recoverable: bool = True):
        super().__init__(
            message=f"证据校验错误: {reason}",
            code="EVIDENCE_GATE",
            recoverable=recoverable,
        )


# 平台反爬/登录墙特征
_BLOCKED_MARKERS = (
    "signin",
    "登录",
    "captcha",
    "verify",
    "unhuman",
    "/account/",
    "403",
    "401",
    "captcha-check",
    "验证码",
    "登录页",
    "sign in",
    "log in",
)

# 正常页面特征（用于区分登录墙和真实内容）
_NORMAL_MARKERS = (
    "<article",
    "<main",
    "content",
    "post-",
    "article-",
)


class EvidenceGate:
    """动作证据校验。"""

    def __init__(
        self,
        verify_enabled: bool = True,
        fetch_timeout_seconds: int = 30,
        project_id: Optional[str] = None,
    ):
        self.verify_enabled = verify_enabled
        self.fetch_timeout = fetch_timeout_seconds
        self.project_id = project_id
        self.logger = get_logger(project_id or "system", agent_id="evidence_gate")

        # 登录页模板指纹（用于相似度比对）
        self._login_page_patterns = [
            r"<form[^>]*action=[\"']*/login",
            r"<input[^>]*type=[\"']password",
            r"signin|sign.in|log.in|登录",
        ]

    async def verify(
        self,
        url: str,
        expected_title: str,
        screenshot_path: Optional[str] = None,
    ) -> EvidenceResult:
        """
        验证已发布 URL。

        流程:
        1. HEAD 预检（快速判断是否可访问）
        2. 如果可访问，执行完整浏览验证
        3. 检测反爬/登录墙
        4. 标题模糊匹配
        5. 记录完整证据链

        Args:
            url: 待验证 URL
            expected_title: 期望的标题
            screenshot_path: 截图路径（可选）

        Returns:
            EvidenceResult
        """
        if not self.verify_enabled:
            self.logger.info(
                "证据验证已禁用（DRY-RUN 模式）",
                event_type="EVIDENCE_GATE_SKIPPED",
            )
            return EvidenceResult(
                url=url,
                verified=False,
                blocked=False,
                detail="DRY-RUN 模式，跳过验证",
            )

        result = EvidenceResult(url=url, expected_title=expected_title)
        result.fetched_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        self.logger.info(
            f"开始证据验证: {url}",
            event_type="EVIDENCE_VERIFY_START",
            extra={"url": url, "expected_title": expected_title},
        )

        # Step 1: HEAD 预检
        head_ok, head_status = await self._head_request(url)
        result.chain.append({"step": 1, "action": "HEAD preflight", "status": "ok" if head_ok else "fail", "http_code": head_status})

        if not head_ok:
            result.blocked = True
            result.block_reason = BlockReason.URL_NOT_ACCESSIBLE
            result.detail = f"URL 不可访问 (HTTP {head_status})"
            self.logger.warning(
                f"HEAD 预检失败: {url} (HTTP {head_status})",
                event_type="EVIDENCE_HEAD_FAIL",
                level="WARNING",
            )
            return result

        # Step 2: 完整浏览验证
        browse_result = await self._browse_verify(url)
        result.chain.extend(browse_result.get("chain", []))

        if browse_result.get("blocked"):
            result.blocked = True
            reason_str = browse_result.get("block_reason", "")
            if "captcha" in reason_str.lower():
                result.block_reason = BlockReason.CAPTCHA
            elif "login" in reason_str.lower() or "signin" in reason_str.lower():
                result.block_reason = BlockReason.LOGIN_WALL
            elif "anti" in reason_str.lower() or "bot" in reason_str.lower():
                result.block_reason = BlockReason.ANTI_BOT
            else:
                result.block_reason = BlockReason.URL_NOT_ACCESSIBLE
            result.detail = browse_result.get("detail", "浏览验证失败")
            return result

        # Step 3: 反爬检测
        anti_bot_score = self._detect_antibot(
            browse_result.get("text", ""),
            head_status,
        )
        if anti_bot_score > 0.7:
            result.blocked = True
            result.block_reason = BlockReason.ANTI_BOT
            result.detail = f"检测到反爬/登录墙 (score={anti_bot_score:.2f})"
            self.logger.warning(
                f"反爬检测命中: {url} (score={anti_bot_score:.2f})",
                event_type="EVIDENCE_ANTIBOT",
                level="WARNING",
            )
            return result

        # Step 4: 标题模糊匹配
        actual_title = browse_result.get("title", "")
        title_match = self._fuzzy_match(expected_title, actual_title)
        result.actual_title = actual_title
        result.title_matched = title_match >= 0.8

        result.chain.append({
            "step": 4,
            "action": "title match",
            "status": "ok" if result.title_matched else "mismatch",
            "expected": expected_title,
            "actual": actual_title,
            "score": title_match,
        })

        if not result.title_matched:
            result.blocked = True
            result.block_reason = BlockReason.TITLE_MISMATCH
            result.detail = f"标题不匹配 (score={title_match:.2f}): 期望 '{expected_title}', 实际 '{actual_title}'"
            self.logger.warning(
                f"标题不匹配: {url}",
                event_type="EVIDENCE_TITLE_MISMATCH",
                level="WARNING",
                extra={"expected": expected_title, "actual": actual_title, "score": title_match},
            )
            return result

        # 全部通过
        result.verified = True
        result.screenshot_path = screenshot_path

        self.logger.info(
            f"证据验证通过: {url}",
            event_type="EVIDENCE_VERIFY_PASS",
            extra={"url": url, "title": actual_title},
        )

        return result

    async def _head_request(self, url: str) -> tuple[bool, int]:
        """
        HEAD 请求预检。

        Returns:
            (是否可访问, HTTP 状态码)
        """
        try:
            async with aiohttp.ClientSession() as session:
                async with session.head(url, timeout=self.fetch_timeout, allow_redirects=True) as resp:
                    return resp.status < 400, resp.status
        except asyncio.TimeoutError:
            return False, 0
        except Exception as e:
            self.logger.debug(f"HEAD 请求异常: {e}")
            return False, 0

    async def _browse_verify(self, url: str) -> dict:
        """
        完整浏览验证。

        Returns:
            {"title": str, "text": str, "blocked": bool, "block_reason": str, "chain": list}
        """
        chain = []
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=self.fetch_timeout, allow_redirects=True) as resp:
                    chain.append({"step": 2, "action": "GET page", "status": "ok", "http_code": resp.status})

                    if resp.status >= 400:
                        return {"blocked": True, "block_reason": f"HTTP {resp.status}", "chain": chain}

                    text = await resp.text()

                    # 检测登录墙
                    for pattern in self._login_page_patterns:
                        if re.search(pattern, text, re.IGNORECASE):
                            # 检查是否有正常内容特征
                            has_normal = any(
                                re.search(normal, text, re.IGNORECASE)
                                for normal in _NORMAL_MARKERS
                            )
                            if not has_normal:
                                return {
                                    "blocked": True,
                                    "block_reason": "login_wall",
                                    "detail": "检测到登录页",
                                    "chain": chain,
                                }

                    # 提取标题
                    title_match = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
                    title = title_match.group(1).strip() if title_match else ""

                    return {
                        "title": title,
                        "text": text[:10000],  # 截断
                        "blocked": False,
                        "chain": chain,
                    }

        except asyncio.TimeoutError:
            chain.append({"step": 2, "action": "GET page", "status": "timeout"})
            return {"blocked": True, "block_reason": "timeout", "chain": chain}
        except Exception as e:
            chain.append({"step": 2, "action": "GET page", "status": "error", "error": str(e)})
            return {"blocked": True, "block_reason": str(e), "chain": chain}

    def _detect_antibot(self, page_text: str, http_status: int) -> float:
        """
        检测反爬/登录墙。

        返回 0-1 的分数，越高越可能是反爬/登录墙。
        """
        score = 0.0

        # HTTP 状态码
        if http_status in (403, 401):
            score += 0.5
        elif http_status == 302:
            score += 0.2

        # 关键词匹配
        for marker in _BLOCKED_MARKERS:
            if marker.lower() in page_text.lower():
                score += 0.1

        # 登录页特征
        for pattern in self._login_page_patterns:
            if re.search(pattern, page_text, re.IGNORECASE):
                score += 0.3

        return min(1.0, score)

    def _fuzzy_match(self, expected: str, actual: str) -> float:
        """
        标题模糊匹配。

        使用简单的包含 + 长度比例计算相似度。
        """
        if not expected or not actual:
            return 0.0

        expected_lower = expected.lower().strip()
        actual_lower = actual.lower().strip()

        # 完全匹配
        if expected_lower == actual_lower:
            return 1.0

        # 包含匹配
        if expected_lower in actual_lower or actual_lower in expected_lower:
            # 计算长度比例
            min_len = min(len(expected_lower), len(actual_lower))
            max_len = max(len(expected_lower), len(actual_lower))
            return min_len / max_len if max_len > 0 else 0.0

        # 部分匹配：计算共同字符比例
        expected_words = set(expected_lower.split())
        actual_words = set(actual_lower.split())

        if not expected_words or not actual_words:
            return 0.0

        intersection = expected_words & actual_words
        union = expected_words | actual_words

        return len(intersection) / len(union) if union else 0.0
