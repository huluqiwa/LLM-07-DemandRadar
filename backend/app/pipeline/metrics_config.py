"""指标计算（DR-023）的静态配置读取与校验。

从项目 `config/metrics.yaml` 读取强类型配置；缺字段、类型错、阈值乱序或除数为 0
直接抛错，不允许带病启动或静默使用默认值。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file


class GradeThresholds(BaseModel):
    """缺口分分档阈值：左闭右开 `>=extreme` 极高 ... `<low` 观察。"""

    extreme: float = Field(ge=0.0)
    high: float = Field(ge=0.0)
    mid: float = Field(ge=0.0)
    low: float = Field(ge=0.0)

    @model_validator(mode="after")
    def _validate_order(self) -> GradeThresholds:
        if not (self.extreme > self.high > self.mid > self.low >= 0.0):
            raise ValueError("grade_thresholds 必须满足 extreme > high > mid > low >= 0")
        return self


class MetricSignalConfig(BaseModel):
    """信号强度 A/B/C 的门槛配置。"""

    a_min_evidence: int = Field(ge=1, le=1_000_000)
    a_min_products: int = Field(ge=1, le=1_000_000)
    b_min_evidence: int = Field(ge=1, le=1_000_000)
    b_max_evidence: int = Field(ge=1, le=1_000_000)
    b_min_products: int = Field(ge=1, le=1_000_000)
    b_max_products: int = Field(ge=1, le=1_000_000)

    @model_validator(mode="after")
    def _validate_ranges(self) -> MetricSignalConfig:
        if self.b_min_evidence > self.b_max_evidence:
            raise ValueError("signal.b_min_evidence 不能大于 b_max_evidence")
        if self.b_min_products > self.b_max_products:
            raise ValueError("signal.b_min_products 不能大于 b_max_products")
        if self.b_max_evidence >= self.a_min_evidence:
            raise ValueError("signal.b_max_evidence 必须小于 a_min_evidence（A/B 档不重叠）")
        return self


class MetricsConfig(BaseModel):
    """`config/metrics.yaml` 的强类型视图（DR-023 全部口径参数）。"""

    schema_version: int = Field(ge=1, le=100)
    window_days: int = Field(ge=1, le=3650)
    negative_max_rating: int = Field(ge=1, le=5)
    min_sample_evidence: int = Field(ge=1, le=1_000_000)
    volume_divisor: float = Field(gt=0.0, le=100.0)
    freshness_half_life_days: float = Field(gt=0.0, le=3650.0)
    unresolved: float = Field(ge=0.0, le=10.0)
    trend_window_days: int = Field(ge=1, le=365)
    trend_min_side_count: int = Field(ge=1, le=10_000)
    trend_threshold: float = Field(ge=0.0, le=1.0)
    grade_thresholds: GradeThresholds
    signal: MetricSignalConfig

    @model_validator(mode="after")
    def _validate_windows(self) -> MetricsConfig:
        if 2 * self.trend_window_days > self.window_days:
            raise ValueError(
                "trend_window_days 的两倍不能超过 window_days（趋势窗口须在30日窗口内）"
            )
        return self


def load_metrics_config(path: Path | None = None) -> MetricsConfig:
    """读取并校验 `metrics.yaml`。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths.find_config_file` 定位。
    异常:
        FileNotFoundError / pydantic.ValidationError / yaml.YAMLError: 配置缺失或不合法。
    """
    cfg_path = path or find_config_file("metrics.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return MetricsConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_metrics_config() -> MetricsConfig:
    """进程级缓存读取指标配置（改文件后重启生效）。"""
    return load_metrics_config()
