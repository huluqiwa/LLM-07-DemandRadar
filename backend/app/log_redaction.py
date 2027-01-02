"""日志脱敏：避免只读分享 token 通过 uvicorn access log 暴露（DR-054 GWT-6）。"""

from __future__ import annotations

import logging
import re

_SHARE_PATH_RE = re.compile(r"(/api/shared/opportunities/)([^/?#\s]+)")


def redact_share_token(value: str) -> str:
    """把分享路径中的 token 替换为 `[redacted]`，其余文本保持不变。"""
    return _SHARE_PATH_RE.sub(r"\1[redacted]", value)


class ShareTokenRedactionFilter(logging.Filter):
    """uvicorn access 日志过滤器：脱敏分享路径 token。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_share_token(record.msg)
        args = record.args
        if isinstance(args, tuple):
            record.args = tuple(
                redact_share_token(item) if isinstance(item, str) else item for item in args
            )
        elif isinstance(args, dict):
            record.args = {
                key: redact_share_token(item) if isinstance(item, str) else item
                for key, item in args.items()
            }
        return True


def install_access_log_redaction() -> None:
    """给 uvicorn.access logger 安装脱敏过滤器（幂等）。"""
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, ShareTokenRedactionFilter) for item in logger.filters):
        logger.addFilter(ShareTokenRedactionFilter())
