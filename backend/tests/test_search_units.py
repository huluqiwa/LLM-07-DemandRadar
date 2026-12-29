"""DR-034 搜索单元测试：归一化、意图打分、配置与模板校验、静态字面量检查。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.paths import find_config_file, find_prompt_file
from app.search_config import SearchConfig, get_search_config
from app.search_intent import (
    CategoryCandidate,
    EvaluativeTerm,
    ProductKey,
    ThemeKeyword,
    compact_query,
    evaluate_intent,
    normalize_query,
)
from app.search_templates import (
    ConclusionTemplates,
    TemplateError,
    TemplateFieldMissing,
    get_conclusion_templates,
    parse_conclusion_templates,
)
from app.search_terms import load_intent_terms_seed

BACKEND_APP = Path(__file__).resolve().parents[1] / "app"


def _products() -> list[ProductKey]:
    """与 dev 语料同形的产品键集合（名称仅为测试数据）。"""
    return [
        ProductKey(1, ("喵喵记账",), True),
        ProductKey(2, ("团团记账",), True),
        ProductKey(3, ("鲨鱼记账",), True),
        ProductKey(4, ("iCost记账", "icost"), True),
        ProductKey(5, ("随手记",), True),
        ProductKey(6, ("笔记助手",), True),
    ]


def _categories() -> list[CategoryCandidate]:
    return [
        CategoryCandidate(1, ("记账理财", "记账"), code="accounting"),
        CategoryCandidate(2, ("笔记与知识库", "笔记"), code="notes"),
    ]


def _themes() -> list[ThemeKeyword]:
    return [
        ThemeKeyword(13, ("开屏", "广告", "弹窗", "会员墙"), 90, code="ads_wall"),
        ThemeKeyword(16, ("会员", "收费", "退款"), 80, code="pricing_vip"),
        ThemeKeyword(15, ("闪退", "卡顿"), 85, code="crash_perf"),
        ThemeKeyword(20, ("推送", "骚扰"), 65, code="notification"),
        ThemeKeyword(25, ("垃圾", "差评"), 20, code="generic_rant"),
    ]


def _terms() -> list[EvaluativeTerm]:
    return [
        EvaluativeTerm("广告", 1.0),
        EvaluativeTerm("会员", 1.0),
        EvaluativeTerm("闪退", 1.0),
        EvaluativeTerm("推送", 1.0),
        EvaluativeTerm("短", 1.0),
    ]


# ------------------------------------------------------------------ 归一化


def test_normalize_and_compact_query() -> None:
    """全角转半角、转小写、压缩空白；紧凑串去掉分隔符。"""
    normalized = normalize_query("  ＡＢＣ　 广告 / 弹窗  ")
    assert normalized == "abc 广告 / 弹窗"
    assert compact_query(normalized) == "abc广告弹窗"
    assert normalize_query("记账 广告") == "记账 广告"
    assert compact_query("记账 广告") == "记账广告"


# ------------------------------------------------------------------ 意图打分


def test_product_exact_wins() -> None:
    """产品名精确命中：置信度 1.0，意图为 product。"""
    result = evaluate_intent(
        "喵喵记账",
        products=_products(),
        categories=_categories(),
        evaluative_terms=_terms(),
        themes=_themes(),
        config=get_search_config(),
    )
    assert result.intent == "product"
    assert result.source == "scored"
    assert result.confidence == 1.0
    assert result.product_id == 1
    # 品类别名“记账”被包含只给 0.85，不抢产品意图
    assert result.scores["explore"] == 0.85


def test_category_plus_evaluative_gives_verify() -> None:
    """品类词 + 评价词：verify 得 1.0（0.90 + 0.10），并映射到对应主题。"""
    result = evaluate_intent(
        "记账 广告",
        products=_products(),
        categories=_categories(),
        evaluative_terms=_terms(),
        themes=_themes(),
        config=get_search_config(),
    )
    assert result.intent == "verify_hypothesis"
    assert result.source == "scored"
    assert result.confidence == 1.0
    assert result.category_id == 1
    assert result.theme_id == 13
    assert result.matched_terms == ("广告",)
    assert result.scores["explore"] == 0.85


def test_single_category_word_gives_explore() -> None:
    """品类别名精确命中：explore 0.90；多个产品同前缀不产生产品分。"""
    result = evaluate_intent(
        "记账",
        products=_products(),
        categories=_categories(),
        evaluative_terms=_terms(),
        themes=_themes(),
        config=get_search_config(),
    )
    assert result.intent == "explore"
    assert result.confidence == 0.9
    assert result.category_id == 1
    assert result.scores["product"] == 0.0


def test_unknown_query_falls_back() -> None:
    """全部信号为 0：兜底 verify_hypothesis、source=fallback、置信度 0。"""
    result = evaluate_intent(
        "asdfgh",
        products=_products(),
        categories=_categories(),
        evaluative_terms=_terms(),
        themes=_themes(),
        config=get_search_config(),
    )
    assert result.intent == "verify_hypothesis"
    assert result.source == "fallback"
    assert result.confidence == 0.0
    assert result.theme_id is None


def test_length_only_query_triggers_verify_without_theme() -> None:
    """长度超过阈值且无评价词：verify 0.65，不猜主题。"""
    result = evaluate_intent(
        "我很想知道大家平时都是怎么用这个工具的",
        products=_products(),
        categories=_categories(),
        evaluative_terms=_terms(),
        themes=_themes(),
        config=get_search_config(),
    )
    assert result.intent == "verify_hypothesis"
    assert result.source == "scored"
    assert result.confidence == 0.65
    assert result.theme_id is None
    assert result.matched_terms == ()


def test_length_threshold_is_strictly_greater() -> None:
    """紧凑长度等于阈值不给长度分，超过阈值（9 字）才给 0.65。"""
    cfg = get_search_config()
    exact = evaluate_intent(
        "abcdefgh",
        products=[],
        categories=[],
        evaluative_terms=[],
        themes=[],
        config=cfg,
    )
    longer = evaluate_intent(
        "abcdefghi",
        products=[],
        categories=[],
        evaluative_terms=[],
        themes=[],
        config=cfg,
    )
    assert exact.source == "fallback"
    assert exact.confidence == 0.0
    assert longer.source == "scored"
    assert longer.intent == "verify_hypothesis"
    assert longer.confidence == 0.65


def test_product_contains_uses_longest_key() -> None:
    """产品键包含在查询里：得 0.95，并压过品类包含信号。"""
    products = [ProductKey(1, ("喵喵记账", "喵喵"), True)]
    result = evaluate_intent(
        "喵喵记账 好用",
        products=products,
        categories=_categories(),
        evaluative_terms=_terms(),
        themes=_themes(),
        config=get_search_config(),
    )
    assert result.intent == "product"
    assert result.confidence == 0.95
    assert result.product_id == 1


def test_product_unique_prefix_only_when_single_product() -> None:
    """查询是产品键前缀且只命中一个产品给 0.85；命中多个产品则不给分。"""
    cfg = get_search_config()
    unique = evaluate_intent(
        "随手",
        products=_products(),
        categories=[],
        evaluative_terms=[],
        themes=[],
        config=cfg,
    )
    assert unique.intent == "product"
    assert unique.product_id == 5
    assert unique.confidence == 0.85

    shared_products = [
        ProductKey(1, ("记账助手",), True),
        ProductKey(2, ("记账本本",), True),
    ]
    shared = evaluate_intent(
        "记账",
        products=shared_products,
        categories=[],
        evaluative_terms=[],
        themes=[],
        config=cfg,
    )
    assert shared.source == "fallback"
    assert shared.scores["product"] == 0.0


def test_tie_priority_prefers_product_then_configured_order() -> None:
    """并列分按 tie_priority 取；产品优先，可通过配置把 explore 放前面。"""
    base = get_search_config()
    tie_cfg = base.model_copy(
        update={
            "product_unique_prefix": 0.9,
            "category_exact": 0.9,
        }
    )
    products = [ProductKey(9, ("记账助手",), True)]
    categories = [CategoryCandidate(1, ("记账",), code="accounting")]
    result = evaluate_intent(
        "记账",
        products=products,
        categories=categories,
        evaluative_terms=[],
        themes=[],
        config=tie_cfg,
    )
    assert result.scores["product"] == 0.9
    assert result.scores["explore"] == 0.9
    assert result.intent == "product"

    explore_first = tie_cfg.model_copy(
        update={"tie_priority": ["explore", "product", "verify_hypothesis"]}
    )
    result2 = evaluate_intent(
        "记账",
        products=products,
        categories=categories,
        evaluative_terms=[],
        themes=[],
        config=explore_first,
    )
    assert result2.intent == "explore"


def test_term_weight_and_disabled_terms() -> None:
    """关掉词条或权重过低时不命中；评价分 = base × weight。"""
    cfg = get_search_config()
    no_terms = evaluate_intent(
        "广告",
        products=_products(),
        categories=_categories(),
        evaluative_terms=[],
        themes=_themes(),
        config=cfg,
    )
    assert no_terms.source == "fallback"
    assert no_terms.confidence == 0.0

    low_weight = evaluate_intent(
        "广告",
        products=_products(),
        categories=_categories(),
        evaluative_terms=[EvaluativeTerm("广告", 0.5)],
        themes=_themes(),
        config=cfg,
    )
    assert low_weight.source == "fallback"
    assert low_weight.confidence == 0.45


def test_theme_mapping_uses_priority_and_requires_exact_keyword() -> None:
    """多词命中按主题 priority 取首个；未出现在主题关键词里的词不映射主题。"""
    matched = evaluate_intent(
        "会员 广告",
        products=[],
        categories=[],
        evaluative_terms=_terms(),
        themes=_themes(),
        config=get_search_config(),
    )
    assert matched.theme_id == 13  # ads_wall priority 90 > pricing_vip 80

    unmatched = evaluate_intent(
        "短 语",
        products=[],
        categories=[],
        evaluative_terms=[EvaluativeTerm("短语", 1.0)],
        themes=_themes(),
        config=get_search_config(),
    )
    assert unmatched.theme_id is None


def test_single_char_terms_are_ignored() -> None:
    """评价词长度小于 2 不参与匹配。"""
    result = evaluate_intent(
        "短",
        products=[],
        categories=[],
        evaluative_terms=_terms(),
        themes=_themes(),
        config=get_search_config(),
    )
    assert result.matched_terms == ()
    assert result.source == "fallback"


# ------------------------------------------------------------------ 配置


def test_search_config_loads_expected_defaults() -> None:
    cfg = get_search_config()
    assert cfg.max_query_chars == 100
    assert cfg.min_score == 0.55
    assert cfg.embedding_timeout_ms == 500
    assert cfg.tie_priority == ["product", "verify_hypothesis", "explore"]
    assert cfg.reference_cache_ttl_seconds == 30


def test_search_config_rejects_bad_tie_priority() -> None:
    """并列优先级缺项或重复时校验失败。"""
    raw = yaml.safe_load(find_config_file("search.yaml").read_text(encoding="utf-8"))
    raw["tie_priority"] = ["product"]
    with pytest.raises(ValidationError):
        SearchConfig.model_validate(raw)


def test_search_config_rejects_bad_weights() -> None:
    raw = yaml.safe_load(find_config_file("search.yaml").read_text(encoding="utf-8"))
    raw["min_score"] = 1.5
    with pytest.raises(ValidationError):
        SearchConfig.model_validate(raw)


# ------------------------------------------------------------------ 模板


def test_templates_contain_all_sections_and_render() -> None:
    templates = get_conclusion_templates()
    fallback = templates.render("fallback")
    assert fallback.strip()
    rendered = templates.render(
        "verify_with_category",
        {
            "category_name": "记账理财",
            "product_count": "4",
            "theme_name": "开屏与会员墙",
            "evidence_count": "224",
            "top_product": "喵喵记账",
            "top_product_evidence_count": "128",
        },
    )
    assert "记账理财" in rendered and "224" in rendered and "喵喵记账" in rendered


def test_template_missing_field_raises() -> None:
    templates = get_conclusion_templates()
    with pytest.raises(TemplateFieldMissing):
        templates.render("verify_general", {"product_count": "1"})
    with pytest.raises(TemplateFieldMissing):
        templates.render(
            "verify_general",
            {
                "product_count": "1",
                "theme_name": " ",
                "evidence_count": "1",
                "top_product": "甲",
                "top_product_evidence_count": "1",
            },
        )


def test_template_substitution_is_single_scan() -> None:
    """替换值里再含占位符不会被二次展开，也不使用 str.format。"""
    templates = ConclusionTemplates(sections={"fallback": "{a}"})
    assert templates.render("fallback", {"a": "{b}", "b": "boom"}) == "{b}"


def _raw_template_with(**overrides: str) -> str:
    """用合法模板文本构造测试输入，仅替换指定段落。"""
    raw = find_prompt_file("conclusion.md").read_text(encoding="utf-8")
    for key, value in overrides.items():
        raw = re.sub(
            rf"\[{key}\][^\[]*",
            f"[{key}]\n{value}\n\n",
            raw,
            count=1,
        )
    return raw


def test_template_unknown_placeholder_rejected() -> None:
    raw = _raw_template_with(fallback="这里没有占位符 {unknown_key}")
    with pytest.raises(TemplateError):
        parse_conclusion_templates(raw)


def test_template_missing_section_rejected() -> None:
    raw = find_prompt_file("conclusion.md").read_text(encoding="utf-8")
    raw = re.sub(r"\[fallback\][^\[]*", "", raw)
    with pytest.raises(TemplateError):
        parse_conclusion_templates(raw)


def test_template_unknown_section_rejected() -> None:
    raw = find_prompt_file("conclusion.md").read_text(encoding="utf-8")
    raw = raw + "\n[extra_section]\n内容\n"
    with pytest.raises(TemplateError):
        parse_conclusion_templates(raw)


# ------------------------------------------------------------------ 种子与静态检查


def test_intent_terms_seed_loads() -> None:
    seed = load_intent_terms_seed()
    assert len(seed.evaluative) >= 20
    assert len(seed.category_aliases) >= 13
    codes = {item.category_code for item in seed.category_aliases}
    assert len(codes) == 13


def test_gwt5_no_intent_seed_terms_in_app_code() -> None:
    """DR-034 静态检查：backend/app 源码不得出现种子词表的任意词条字面量。"""
    seed = load_intent_terms_seed()
    terms = {item.term for item in seed.evaluative} | {item.term for item in seed.category_aliases}
    sources = {
        path: path.read_text(encoding="utf-8")
        for path in BACKEND_APP.rglob("*.py")
        if ".venv" not in path.parts
    }
    leaks: list[str] = []
    for path, text in sources.items():
        for term in sorted(terms):
            if term in text:
                leaks.append(f"{path.relative_to(BACKEND_APP)} 含词条 {term!r}")
    assert not leaks, "代码中出现意图种子词条字面量：\n" + "\n".join(leaks)


def test_gwt7_no_conclusion_copy_in_app_code() -> None:
    """DR-034 静态检查：结论文案只存在于模板文件，源码不写死整句或长片段。"""
    templates = get_conclusion_templates()
    sources = {
        path: path.read_text(encoding="utf-8")
        for path in BACKEND_APP.rglob("*.py")
        if ".venv" not in path.parts
    }
    fallback = templates.sections["fallback"].strip()
    assert fallback

    chunks: set[str] = {fallback}
    for content in templates.sections.values():
        bare = re.sub(r"\{[a-z_][a-z0-9_]*\}", "", content)
        bare = re.sub(r"\s+", "", bare)
        for chunk in re.split(r"[，。；：、（）「」！？,.;:!?]", bare):
            if len(chunk) >= 6:
                chunks.add(chunk)

    leaks: list[str] = []
    for path, text in sources.items():
        for chunk in sorted(chunks):
            if chunk in text:
                leaks.append(f"{path.relative_to(BACKEND_APP)} 含模板文案片段 {chunk!r}")
    assert not leaks, "代码中出现结论文案字面量：\n" + "\n".join(leaks)
