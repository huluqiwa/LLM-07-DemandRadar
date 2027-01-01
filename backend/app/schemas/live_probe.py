"""DR-050 实时联想公开接口结构。"""

from __future__ import annotations

from pydantic import BaseModel


class LiveProbeSource(BaseModel):
    """一个来源的实时候选词。"""

    source: str
    label: str
    terms: list[str]


class LiveProbeResponse(BaseModel):
    """实时联想结果；degraded 表示外部源全部失败/熔断。"""

    query: str
    sources: list[LiveProbeSource]
    degraded: bool = False
    cached: bool = False
    blocked: bool = False
