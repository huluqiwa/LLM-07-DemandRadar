"""DR-048 需求探针公开接口结构。"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel


class DemandProbeSource(BaseModel):
    """一个来源的最好排名。"""

    source: str
    label: str
    best_rank: int


class DemandProbeRawExample(BaseModel):
    """一条原始联想样例（来源/模板/原句/排名/日期）。"""

    source: str
    seed: str
    term: str
    position: int = 0
    fetched_date: date | None = None


class DemandProbeItem(BaseModel):
    """一个需求探针。"""

    id: int
    term: str
    sources: list[DemandProbeSource]
    source_count: int
    best_rank: int
    days_seen: int
    related_evidence_count: int = 0
    raw_examples: list[DemandProbeRawExample] = []
    first_seen: date | None = None
    last_seen: date | None = None


class DemandProbeListResponse(BaseModel):
    """需求探针 Top N。"""

    items: list[DemandProbeItem]
    total: int
    window_days: int
    data_updated_at: date | None = None
