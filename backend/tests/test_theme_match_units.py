"""DR-021 主题归类纯函数单元测试（GWT-1 / GWT-2 / GWT-5 + 容错边界）。

不连数据库：只测 `app.pipeline.theme_match` 的匹配 / 仲裁 / 审计函数，
以及 `app.pipeline.theme_config` 的种子词表读取与「代码无关键词字面量」静态断言。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from app.pipeline.theme_config import load_theme_seed
from app.pipeline.theme_match import (
    ThemeRule,
    build_audit,
    classify_text,
    compile_rules,
    match_theme,
    normalize_text,
)

ADS_KEYWORDS = ("开屏", "广告", "弹窗", "会员墙")


def _rule(
    theme_id: int,
    code: str,
    *,
    keywords: tuple[str, ...] = (),
    regex_patterns: tuple[str, ...] = (),
    priority: int = 0,
    is_active: bool = True,
) -> ThemeRule:
    """构造一条主题规则（测试数据）。"""
    return ThemeRule(
        id=theme_id,
        code=code,
        priority=priority,
        keywords=keywords,
        regex_patterns=regex_patterns,
        is_active=is_active,
    )


# ------------------------------------------------------------------ 归一


def test_normalize_text_nfkc_and_casefold() -> None:
    """全角字母/空格与大小写统一，中文保持原样。"""
    assert normalize_text("ＡＤ　广告  AbC") == "ad 广告  abc"
    assert normalize_text("") == ""


# ------------------------------------------------------------------ GWT-1


def test_gwt1_keyword_hit_on_given_evidence_text() -> None:
    """GWT-1：关键词含 开屏|广告|弹窗|会员墙，正文含"广告" → 归到该主题。"""
    compiled = compile_rules([_rule(1, "ads_wall", keywords=ADS_KEYWORDS, priority=90)])
    result = classify_text("每次打开都要看 5 秒广告", compiled)
    assert result.winner is not None
    assert result.winner.code == "ads_wall"
    assert result.winner.theme_id == 1
    assert "keyword:广告" in result.winner.hits


def test_each_keyword_in_list_matches() -> None:
    """关键词列表里每个词都能单独命中（开屏 / 弹窗 / 会员墙）。"""
    compiled = compile_rules([_rule(1, "ads_wall", keywords=ADS_KEYWORDS, priority=90)])
    for text, expected in [
        ("一打开就开屏", "keyword:开屏"),
        ("又弹窗了", "keyword:弹窗"),
        ("不充钱就看会员墙", "keyword:会员墙"),
    ]:
        result = classify_text(text, compiled)
        assert result.winner is not None
        assert expected in result.winner.hits


def test_regex_hit_is_case_insensitive_and_recorded() -> None:
    """正则命中记 `regex:<pattern>`，并做大小写不敏感匹配。"""
    compiled = compile_rules([_rule(1, "ads_wall", regex_patterns=("VIP.{0,3}WALL",), priority=1)])
    result = classify_text("看到 vip wall 就烦", compiled)
    assert result.winner is not None
    assert result.winner.hits == ("regex:VIP.{0,3}WALL",)


def test_keyword_match_after_nfkc_normalization() -> None:
    """正文里的全角字符先归一，能命中半角关键词。"""
    compiled = compile_rules([_rule(1, "ads", keywords=("vip",), priority=1)])
    result = classify_text("这 ＶＩＰ 太贵了", compiled)
    assert result.winner is not None and result.winner.code == "ads"


def test_match_theme_returns_empty_when_no_hit() -> None:
    """无命中返回空元组。"""
    compiled = compile_rules([_rule(1, "ads", keywords=("广告",), priority=90)])
    assert match_theme(normalize_text("今天天气不错"), compiled[0]) == ()


# ------------------------------------------------------------------ GWT-2


def test_gwt2_two_themes_hit_higher_priority_wins_and_loser_kept() -> None:
    """GWT-2：两主题同中，priority 高者胜，落选者保留在 matched 中供审计。"""
    compiled = compile_rules(
        [
            _rule(1, "ads_wall", keywords=("广告",), priority=90),
            _rule(2, "ui_ux", keywords=("广告", "难用"), priority=50),
        ]
    )
    result = classify_text("广告太多而且难用", compiled)
    assert result.winner is not None and result.winner.code == "ads_wall"
    assert [h.code for h in result.matched] == ["ads_wall", "ui_ux"]
    loser = result.matched[1]
    assert set(loser.hits) == {"keyword:广告", "keyword:难用"}
    assert loser.priority == 50


def test_tie_priority_prefers_more_hits_then_smaller_theme_id() -> None:
    """同 priority：命中条数多者胜；再相同取 theme_id 小者（确定性）。"""
    compiled = compile_rules(
        [
            _rule(7, "b_more_hits", keywords=("广告", "弹窗"), priority=10),
            _rule(3, "a_one_hit", keywords=("广告",), priority=10),
        ]
    )
    result = classify_text("弹窗广告", compiled)
    assert result.winner is not None and result.winner.code == "b_more_hits"

    compiled2 = compile_rules(
        [
            _rule(7, "b", keywords=("广告",), priority=10),
            _rule(3, "a", keywords=("广告",), priority=10),
        ]
    )
    result2 = classify_text("广告", compiled2)
    assert result2.winner is not None and result2.winner.code == "a"
    assert [h.code for h in result2.matched] == ["a", "b"]


def test_matched_order_is_arbitration_order() -> None:
    """matched 按仲裁顺序排（第一个即 winner）：priority 降序。"""
    compiled = compile_rules(
        [
            _rule(1, "low", keywords=("广告",), priority=1),
            _rule(2, "high", keywords=("广告",), priority=99),
            _rule(3, "mid", keywords=("广告",), priority=40),
        ]
    )
    result = classify_text("广告", compiled)
    assert [h.code for h in result.matched] == ["high", "mid", "low"]
    assert result.winner is not None and result.winner.code == "high"


def test_build_audit_records_winner_and_losers() -> None:
    """审计 JSON：winner 是 code（未命中为 None），matched 含落选主题与命中方式。"""
    compiled = compile_rules(
        [
            _rule(1, "ads_wall", keywords=("广告",), priority=90),
            _rule(2, "ui_ux", keywords=("难用",), priority=50),
        ]
    )
    result = classify_text("广告太难用", compiled)
    audit = build_audit(result)
    assert audit == {
        "winner": "ads_wall",
        "matched": [
            {"code": "ads_wall", "priority": 90, "hits": ["keyword:广告"]},
            {"code": "ui_ux", "priority": 50, "hits": ["keyword:难用"]},
        ],
    }


def test_build_audit_for_unmatched() -> None:
    """未命中：winner=None、matched 为空。"""
    assert build_audit(classify_text("普通评论", ())) == {"winner": None, "matched": []}


# ------------------------------------------------------------------ 边界


def test_empty_body_never_matches() -> None:
    """空正文 / 纯空白直接判未命中。"""
    compiled = compile_rules([_rule(1, "ads", keywords=("广告",), priority=90)])
    for text in ("", "   ", "\n\t"):
        result = classify_text(text, compiled)
        assert result.winner is None and result.matched == ()


def test_inactive_theme_and_empty_rule_never_match() -> None:
    """is_active=False 不参与；没有规则的主题永不命中。"""
    compiled = compile_rules(
        [
            _rule(1, "disabled", keywords=("广告",), priority=99, is_active=False),
            _rule(2, "no_rules", priority=98),
            _rule(3, "blank_rules", keywords=(" ", ""), regex_patterns=("", "  "), priority=10),
        ]
    )
    assert classify_text("广告", compiled).winner is None


def test_invalid_regex_is_skipped_with_warning(caplog) -> None:
    """非法正则跳过并写 warning，同主题的关键词仍然生效；不抛异常。"""
    rule = _rule(
        1,
        "ads",
        keywords=("广告",),
        regex_patterns=("(", "开屏.{0,4}"),
        priority=1,
    )
    with caplog.at_level(logging.WARNING):
        compiled = compile_rules([rule])
    assert any("invalid theme regex" in rec.message for rec in caplog.records)
    result = classify_text("一打开就开屏广告", compiled)
    assert result.winner is not None
    assert "keyword:广告" in result.winner.hits
    assert any(h.startswith("regex:开屏") for h in result.winner.hits)
    assert not any(h == "regex:(" for h in result.winner.hits)


def test_compiled_regex_has_ignorecase_flag() -> None:
    """编译出的正则带 IGNORECASE。"""
    compiled = compile_rules([_rule(1, "ads", regex_patterns=("abc",), priority=1)])
    assert isinstance(compiled[0].regexes[0], re.Pattern)
    assert compiled[0].regexes[0].flags & re.IGNORECASE


# ------------------------------------------------------------------ 种子词表 & GWT-5


def test_seed_file_has_expected_themes() -> None:
    """种子词表 13 个主题（12 个具体抱怨 + 泛化差评兜底）、code 唯一；含 GWT-1 的 4 个关键词。"""
    cfg = load_theme_seed()
    codes = [t.code for t in cfg.themes]
    assert len(codes) == 13 and len(set(codes)) == 13
    by_code = {t.code: t for t in cfg.themes}
    ads = by_code["ads_wall"]
    assert ads.name == "开屏广告与会员墙"
    assert {"开屏", "广告", "弹窗", "会员墙"} <= set(ads.keywords)
    # 泛化差评主题优先级必须低于所有具体抱怨主题，避免抢走具体主题
    rant = by_code["generic_rant"]
    assert rant.priority < min(t.priority for t in cfg.themes if t.code != "generic_rant")
    for theme in cfg.themes:
        assert theme.keywords or theme.regex_patterns
    # 父级引用必须指向种子里的主题
    for theme in cfg.themes:
        if theme.parent_code is not None:
            assert theme.parent_code in by_code


def test_gwt5_no_theme_keyword_literals_in_app_code() -> None:
    """GWT-5：静态断言 backend/app 下所有 Python 源码都不含任何主题关键词字面量。"""
    cfg = load_theme_seed()
    keywords = {kw for t in cfg.themes for kw in t.keywords if kw.strip()}
    assert keywords, "种子词表关键词为空，静态检查无意义"
    backend_app = Path(__file__).resolve().parents[1] / "app"
    sources = {
        p: p.read_text(encoding="utf-8")
        for p in backend_app.rglob("*.py")
        if ".venv" not in p.parts
    }
    assert sources, "未找到 app 源码"
    leaks: list[str] = []
    for path, text in sources.items():
        for kw in sorted(keywords):
            if kw in text:
                leaks.append(f"{path.relative_to(backend_app)} 含关键词 {kw!r}")
    assert not leaks, "代码中出现主题关键词字面量：\n" + "\n".join(leaks)
