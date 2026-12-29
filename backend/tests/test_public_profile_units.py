"""DR-032 竞品档案页纯函数单元测试（不依赖数据库）。"""

from __future__ import annotations

from datetime import date

from app.repositories.public_products import PeerProductRow
from app.schemas.public import ProfileTheme
from app.services.public_profile import (
    _coverage_flags,
    build_comparison_rows,
    build_feature_gaps,
    build_status_line,
    build_substitutes,
    compute_coverage_days,
    evaluate_sample_sufficiency,
    normalize_themes,
    select_top_actionable_theme,
)


def _theme(
    theme_id: int | None,
    code: str,
    name: str,
    *,
    cnt: int = 1,
    share: float = 0.1,
    gap: float | None = 1.0,
    unclassified: bool = False,
) -> ProfileTheme:
    return ProfileTheme(
        theme_id=theme_id,
        theme_code=code,
        theme_name=name,
        negative_count=cnt,
        share=share,
        gap_score=gap,
        gap_grade="中" if gap is not None else None,
        is_unclassified=unclassified,
    )


def test_coverage_days_is_inclusive_and_handles_missing() -> None:
    """覆盖天数为闭区间：11-25 至 12-12 共 18 天；缺日期为 0。"""
    assert compute_coverage_days(date(2026, 11, 25), date(2026, 12, 12)) == 18
    assert compute_coverage_days(None, date(2026, 12, 12)) == 0
    assert compute_coverage_days(date(2026, 12, 12), None) == 0


def test_coverage_flags_mark_stale_and_short_windows() -> None:
    """横幅的覆盖区间前提：数据止于窗口前算停滞；窗口没被包住算不足；边界正好相接不算。"""
    windows = {
        "previous_start": date(2026, 12, 9),
        "recent_start": date(2026, 12, 16),
        "recent_end": date(2026, 12, 22),
    }
    full = dict(coverage_start=date(2026, 11, 1), coverage_end=date(2026, 12, 22))
    assert _coverage_flags(**full, **windows) == (False, False)
    # 覆盖区间正好等于两个窗口的并集：相接不算不足
    exact = dict(coverage_start=date(2026, 12, 9), coverage_end=date(2026, 12, 22))
    assert _coverage_flags(**exact, **windows) == (False, False)
    # 停滞：覆盖终点早于最近窗口起点（差一天也算）
    stale = dict(coverage_start=date(2026, 11, 1), coverage_end=date(2026, 12, 15))
    assert _coverage_flags(**stale, **windows) == (True, False)
    # 不足：覆盖起点晚于上一窗口起点
    late_start = dict(coverage_start=date(2026, 12, 12), coverage_end=date(2026, 12, 22))
    assert _coverage_flags(**late_start, **windows) == (False, True)
    # 不足：数据在最近窗口内断掉
    early_end = dict(coverage_start=date(2026, 11, 1), coverage_end=date(2026, 12, 18))
    assert _coverage_flags(**early_end, **windows) == (False, True)
    # 覆盖边界未知：不做任何标记
    assert _coverage_flags(coverage_start=None, coverage_end=None, **windows) == (False, False)
    assert _coverage_flags(coverage_start=None, coverage_end=date(2026, 12, 22), **windows) == (
        False,
        False,
    )
    # 只有一侧边界已知：该侧仍可触发标记，未知的一侧不参与判定
    assert _coverage_flags(coverage_start=date(2026, 12, 12), coverage_end=None, **windows) == (
        False,
        True,
    )
    assert _coverage_flags(coverage_start=None, coverage_end=date(2026, 12, 18), **windows) == (
        False,
        True,
    )


def test_sample_sufficiency_returns_both_reasons_when_both_fail() -> None:
    """覆盖 < 30 天与快照证据不足可同时给出两个原因。"""
    reasons = evaluate_sample_sufficiency(
        coverage_days=18, snapshot_sufficient=False, window_days=30
    )
    assert reasons == ["coverage_lt_30d", "evidence_lt_30"]
    assert (
        evaluate_sample_sufficiency(coverage_days=30, snapshot_sufficient=True, window_days=30)
        == []
    )


def test_normalize_themes_fills_unclassified_residual_and_orders_by_gap() -> None:
    """分段按缺口分降序，未归类残差补在最后且占比 = 残差 / 差评总数。"""
    metrics = {
        "themes": [
            {
                "theme_id": 2,
                "theme_code": "crash_perf",
                "theme_name": "闪退",
                "cnt_30d": 1,
                "theme_share": 0.1,
                "gap_score": 0.5,
                "gap_grade": "观察",
            },
            {
                "theme_id": 1,
                "theme_code": "ads_wall",
                "theme_name": "广告",
                "cnt_30d": 7,
                "theme_share": 0.7,
                "gap_score": 42.2,
                "gap_grade": "中",
            },
            {
                "theme_id": 3,
                "theme_code": "zero",
                "theme_name": "零条",
                "cnt_30d": 0,
                "theme_share": 0.0,
                "gap_score": 99.0,
            },
        ]
    }
    themes = normalize_themes(metrics, negative_count_30d=10)
    assert [t.theme_code for t in themes] == ["ads_wall", "crash_perf", "unclassified"]
    assert themes[0].share == 0.7 and themes[0].negative_count == 7
    assert themes[-1].is_unclassified is True
    assert themes[-1].negative_count == 2
    assert themes[-1].share == 0.2
    assert themes[-1].gap_score is None


def test_normalize_themes_returns_empty_when_no_negative() -> None:
    """无差评时不伪造分段。"""
    assert normalize_themes({"themes": [{"theme_id": 1, "cnt_30d": 3}]}, 0) == []
    assert normalize_themes(None, 0) == []


def test_top_actionable_theme_excludes_generic_rant_and_unclassified() -> None:
    """主要可行动主题排除泛化差评和未归类，即使泛化差评缺口分更高。"""
    themes = [
        _theme(1, "generic_rant", "泛化差评", cnt=20, gap=99.0),
        _theme(2, "ads_wall", "广告", cnt=10, gap=42.0),
        _theme(3, "ui_ux", "界面", cnt=2, gap=10.0),
        _theme(None, "unclassified", "未归类", cnt=5, gap=None, unclassified=True),
    ]
    top = select_top_actionable_theme(themes)
    assert top is not None and top.theme_code == "ads_wall"
    assert select_top_actionable_theme([themes[0], themes[3]]) is None


def test_status_line_matches_template_and_insufficient_prefix() -> None:
    """状态句为确定性模板：正常句、样本不足前缀、无差评、无快照。"""
    themes = [
        _theme(1, "ads_wall", "开屏广告与会员墙", cnt=75, share=0.7075, gap=42.22),
        _theme(2, "generic_rant", "泛化差评", cnt=20, share=0.2, gap=50.0),
    ]
    line = build_status_line(
        snapshot_date=date(2026, 12, 22),
        evidence_count_30d=250,
        negative_count_30d=106,
        themes=themes,
        insufficient_reasons=[],
    )
    assert line == (
        "近 30 日共 250 条评论，其中差评 106 条；"
        "主要抱怨集中在「开屏广告与会员墙」（占差评 70.8%，缺口分 42.22）。"
    )
    insufficient = build_status_line(
        snapshot_date=date(2026, 12, 22),
        evidence_count_30d=250,
        negative_count_30d=106,
        themes=themes,
        insufficient_reasons=["coverage_lt_30d"],
    )
    assert insufficient.startswith("样本区间不足：")
    no_negative = build_status_line(
        snapshot_date=date(2026, 12, 22),
        evidence_count_30d=10,
        negative_count_30d=0,
        themes=[],
        insufficient_reasons=["evidence_lt_30"],
    )
    assert no_negative == "样本区间不足：近 30 日共 10 条评论，暂无差评。"
    assert (
        build_status_line(
            snapshot_date=None,
            evidence_count_30d=0,
            negative_count_30d=0,
            themes=[],
            insufficient_reasons=[],
        )
        == "暂无足够数据判断该产品的主要问题。"
    )


def test_feature_gaps_excludes_generic_and_limits_top_n() -> None:
    """功能缺口清单排除泛化差评，按缺口分降序取前 3。"""
    themes = [
        _theme(1, "ads_wall", "广告", cnt=10, gap=42.0),
        _theme(2, "generic_rant", "泛化差评", cnt=20, gap=99.0),
        _theme(3, "ui_ux", "界面", cnt=3, gap=0.38),
        _theme(4, "crash_perf", "闪退", cnt=5, gap=5.0),
        _theme(5, "pricing_vip", "收费", cnt=2, gap=12.0),
    ]
    gaps = build_feature_gaps(themes, limit=3)
    assert [g.theme_id for g in gaps] == [1, 5, 4]
    assert all(g.theme_id != 2 for g in gaps)


def _peer(
    product_id: int,
    *,
    coverage_start: date,
    coverage_end: date,
    evidence_count: int,
    negative_count: int,
    sufficient: bool,
    themes: list[dict],
    is_active: bool = True,
) -> PeerProductRow:
    return PeerProductRow(
        id=product_id,
        name=f"产品{product_id}",
        avg_rating=4.5,
        coverage_start=coverage_start,
        coverage_end=coverage_end,
        snapshot_date=date(2026, 12, 22),
        metrics={
            "evidence_count_30d": evidence_count,
            "negative_count_30d": negative_count,
            "sample_sufficient": sufficient,
            "themes": themes,
        },
        is_active=is_active,
    )


def test_comparison_orders_sufficient_by_gap_then_insufficient_and_marks_current() -> None:
    """横向对照：样本充足按主要主题缺口分降序，不足排末尾并带标记。"""
    peers = [
        _peer(
            1,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=[
                {
                    "theme_id": 1,
                    "theme_code": "ads_wall",
                    "theme_name": "广告",
                    "cnt_30d": 10,
                    "theme_share": 0.25,
                    "gap_score": 10.0,
                }
            ],
        ),
        _peer(
            2,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=[
                {
                    "theme_id": 1,
                    "theme_code": "ads_wall",
                    "theme_name": "广告",
                    "cnt_30d": 15,
                    "theme_share": 0.375,
                    "gap_score": 30.0,
                }
            ],
        ),
        _peer(
            3,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=[
                {
                    "theme_id": 1,
                    "theme_code": "ads_wall",
                    "theme_name": "广告",
                    "cnt_30d": 20,
                    "theme_share": 0.5,
                    "gap_score": 50.0,
                }
            ],
        ),
    ]
    rows = build_comparison_rows(peers, current_product_id=1, window_days=30)
    assert [r.product_id for r in rows] == [3, 2, 1]
    assert next(r for r in rows if r.product_id == 1).is_current is True
    assert all(r.sample_sufficient for r in rows)
    insufficient_rows = build_comparison_rows(
        [peers[0], peers[2]],
        current_product_id=1,
        window_days=60,
    )
    assert [r.product_id for r in insufficient_rows] == [1, 3]
    assert all(r.sample_sufficient is False for r in insufficient_rows)
    assert all(r.sample_label == "样本区间不足" for r in insufficient_rows)


def test_substitutes_picks_same_theme_lower_gap_sorted_asc_and_limited() -> None:
    """替代候选：同主题、缺口分低于本品，升序取前 N，不包含自己。"""
    current = _theme(1, "ads_wall", "广告", cnt=10, gap=40.0)
    peers = [
        _peer(
            1,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=[
                {
                    "theme_id": 1,
                    "theme_code": "ads_wall",
                    "theme_name": "广告",
                    "cnt_30d": 10,
                    "theme_share": 0.25,
                    "gap_score": 40.0,
                }
            ],
        ),
        _peer(
            2,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=[
                {
                    "theme_id": 1,
                    "theme_code": "ads_wall",
                    "theme_name": "广告",
                    "cnt_30d": 10,
                    "theme_share": 0.25,
                    "gap_score": 20.0,
                }
            ],
        ),
        _peer(
            3,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=[
                {
                    "theme_id": 1,
                    "theme_code": "ads_wall",
                    "theme_name": "广告",
                    "cnt_30d": 10,
                    "theme_share": 0.25,
                    "gap_score": 5.0,
                }
            ],
        ),
        _peer(
            4,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=[
                {
                    "theme_id": 1,
                    "theme_code": "ads_wall",
                    "theme_name": "广告",
                    "cnt_30d": 10,
                    "theme_share": 0.25,
                    "gap_score": 50.0,
                }
            ],
        ),
    ]
    substitutes = build_substitutes(
        current_product_id=1, current_top_theme=current, peers=peers, limit=1, window_days=30
    )
    assert [s.product_id for s in substitutes] == [3]
    assert substitutes[0].theme_id == 1
    assert substitutes[0].gap_score == 5.0


def _theme_entry(gap: float) -> list[dict]:
    return [
        {
            "theme_id": 1,
            "theme_code": "ads_wall",
            "theme_name": "广告",
            "cnt_30d": 10,
            "theme_share": 0.25,
            "gap_score": gap,
        }
    ]


def test_substitutes_exclude_inactive_and_insufficient_peers() -> None:
    """替代候选只从在架且样本充足的产品里选：停用、覆盖不足、快照不足的一律排除。"""
    current = _theme(1, "ads_wall", "广告", cnt=10, gap=40.0)
    full = dict(coverage_start=date(2026, 11, 1), coverage_end=date(2026, 12, 22))
    short = dict(coverage_start=date(2026, 12, 10), coverage_end=date(2026, 12, 22))
    peers = [
        _peer(
            2,
            **full,
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(20.0),
        ),
        _peer(
            3,
            **full,
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(5.0),
            is_active=False,
        ),
        _peer(
            4,
            **short,
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(1.0),
        ),
        _peer(
            5,
            **full,
            evidence_count=100,
            negative_count=40,
            sufficient=False,
            themes=_theme_entry(2.0),
        ),
    ]
    substitutes = build_substitutes(
        current_product_id=1, current_top_theme=current, peers=peers, limit=5, window_days=30
    )
    assert [s.product_id for s in substitutes] == [2]


def test_comparison_marks_inactive_rows_and_sorts_them_last() -> None:
    """横向对照：已停用的行带停用标注并排最后；停用行即使缺口分很高也不排前面。"""
    full = dict(coverage_start=date(2026, 11, 1), coverage_end=date(2026, 12, 22))
    peers = [
        _peer(
            1,
            **full,
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(10.0),
        ),
        _peer(
            2,
            **full,
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(50.0),
        ),
        _peer(
            3,
            **full,
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(90.0),
            is_active=False,
        ),
        _peer(
            4,
            coverage_start=date(2026, 12, 10),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(70.0),
        ),
    ]
    rows = build_comparison_rows(peers, current_product_id=1, window_days=30)
    assert [r.product_id for r in rows] == [2, 1, 4, 3]
    by_id = {r.product_id: r for r in rows}
    assert by_id[3].is_active is False
    assert by_id[3].inactive_label == "已停用"
    assert all(by_id[i].is_active is True and by_id[i].inactive_label is None for i in (1, 2, 4))
    # 已停用行仍然保留样本判定结果，前端优先展示停用原因
    assert by_id[4].sample_sufficient is False and by_id[4].sample_label == "样本区间不足"


def test_substitutes_returns_empty_when_all_candidates_excluded() -> None:
    """候选全被排除（停用 / 覆盖不足 / 快照不足）时返回空列表。"""
    current = _theme(1, "ads_wall", "广告", cnt=10, gap=40.0)
    full = dict(coverage_start=date(2026, 11, 1), coverage_end=date(2026, 12, 22))
    peers = [
        _peer(
            2,
            **full,
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(5.0),
            is_active=False,
        ),
        _peer(
            3,
            coverage_start=date(2026, 12, 10),
            coverage_end=date(2026, 12, 22),
            evidence_count=100,
            negative_count=40,
            sufficient=True,
            themes=_theme_entry(1.0),
        ),
        _peer(
            4,
            **full,
            evidence_count=100,
            negative_count=40,
            sufficient=False,
            themes=_theme_entry(2.0),
        ),
    ]
    assert (
        build_substitutes(
            current_product_id=1, current_top_theme=current, peers=peers, limit=3, window_days=30
        )
        == []
    )
