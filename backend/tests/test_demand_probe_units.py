"""DR-048 需求探针：公开联想解析、模板剥离与清洗聚合单元测试。"""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from app.collector.base import FetchError
from app.collector.demand_sources import (
    HttpDemandSource,
    parse_360,
    parse_baidu_jsonp,
    parse_bilibili,
    parse_sogou_jsonp,
)
from app.demand_probe_config import DemandProbeConfig, get_demand_probe_config
from app.services.demand_probe import (
    clean_term,
    is_valid_term,
    normalize_records,
    strip_template,
)


def test_parse_public_suggestions() -> None:
    """百度/360/搜狗/B 站四种响应均解析为按排名去重词条。"""
    baidu = 'window.baidu.sug({q:"x",p:false,s:["记账软件","记账 广告","记账软件"]});'
    assert parse_baidu_jsonp(baidu, limit=10) == ["记账软件", "记账 广告"]
    assert parse_360({"result": [{"word": "记账表格"}, {"word": "记账app"}]}, limit=1) == [
        "记账表格"
    ]
    sogou = 'window.sogou.sug(["记账",["记账软件","记账表格"]],-1);'
    assert parse_sogou_jsonp(sogou, limit=10) == ["记账软件", "记账表格"]
    bili = {"result": {"tag": [{"term": "记账app推荐"}, {"term": "记账软件"}]}}
    assert parse_bilibili(bili, limit=10) == ["记账app推荐", "记账软件"]


def test_parse_malformed_payload_raises_fetch_error() -> None:
    """GWT-5：结构异常必须抛 FetchError（记为单源失败），不能静默当空结果。"""
    with pytest.raises(FetchError):
        parse_360({"unexpected": []}, limit=10)
    with pytest.raises(FetchError):
        parse_bilibili({"result": {}}, limit=10)
    with pytest.raises(FetchError):
        parse_baidu_jsonp("not-jsonp", limit=10)
    with pytest.raises(FetchError):
        parse_sogou_jsonp("not-jsonp", limit=10)


def test_strip_template_and_validation() -> None:
    """模板前缀大小写/空格不敏感；长度/中文/黑名单生效。"""
    cfg = get_demand_probe_config()
    assert strip_template("有没有一个App可以看会计的书", cfg.templates) == "看会计的书"
    assert strip_template("有没有一个小程序可以记录客户照片", cfg.templates) == "记录客户照片"
    assert strip_template("普通联想词", cfg.templates) == "普通联想词"
    assert (
        strip_template("有没有可以共享文档的小程序", cfg.templates + cfg.strip_prefixes)
        == "共享文档的小程序"
    )
    assert (
        strip_template("有没有什么app可以录入门禁卡", cfg.templates + cfg.strip_prefixes)
        == "录入门禁卡"
    )
    assert clean_term("检测初级会计题目的。") == "检测初级会计题目"
    assert is_valid_term("记录客户照片", cfg) is True
    assert is_valid_term("赚钱", cfg) is False
    assert is_valid_term("abc", cfg) is False


def test_normalize_merges_sources_dates_and_ranks() -> None:
    """同句跨源合并来源/最好排名/日期，黑名单被丢弃。"""
    cfg = get_demand_probe_config()
    rows = [
        SimpleNamespace(
            term="有没有一个app可以记录单词",
            source="baidu",
            seed=cfg.templates[0],
            position=2,
            fetched_date=date(2027, 1, 1),
        ),
        SimpleNamespace(
            term="有没有一个网站可以记录单词",
            source="360",
            seed=cfg.templates[2],
            position=5,
            fetched_date=date(2027, 1, 1),
        ),
        SimpleNamespace(
            term="有没有一个app可以赚钱",
            source="baidu",
            seed=cfg.templates[0],
            position=1,
            fetched_date=date(2027, 1, 1),
        ),
    ]
    grouped = normalize_records(rows, cfg)
    assert len(grouped) == 1
    entry = next(iter(grouped.values()))
    assert entry["term"] == "记录单词"
    assert entry["sources"] == {"baidu": 2, "360": 5}
    assert entry["dates"] == {date(2027, 1, 1)}
    assert len(entry["examples"]) == 2


def test_config_validates_endpoint_and_blocklist() -> None:
    """端点缺 {seed}/非法黑名单正则启动失败。"""
    raw = get_demand_probe_config().model_dump()
    raw["sources"]["baidu"]["endpoint"] = "https://example.invalid/no-seed"
    with pytest.raises(ValueError):
        DemandProbeConfig.model_validate(raw)
    raw = get_demand_probe_config().model_dump()
    raw["blocklist_patterns"] = ["("]
    with pytest.raises(ValueError):
        DemandProbeConfig.model_validate(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("有没有什么app可以录入门禁卡", "录入门禁卡"),
        ("有什么好的app可以推荐", "推荐"),
        ("一个网站可以看抖音合集", "看抖音合集"),
        ("网站可以共享文档", "共享文档"),
        ("有没有一个小程序可以记账", "记账"),
    ],
)
def test_strip_prefix_variants(raw: str, expected: str) -> None:
    """真实联想里的模板变体都要被剥离，避免把搜索脚手架当需求句。"""
    cfg = get_demand_probe_config()
    assert strip_template(raw, cfg.templates + cfg.strip_prefixes) == expected


async def test_http_source_public_only_and_url_encoded() -> None:
    """GWT-6：只带普通 UA/Accept，不携带 Cookie/登录态，种子做 URL 编码。"""
    cfg = get_demand_probe_config()
    seen: dict[str, str] = {}

    cookies: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        cookies.append(request.headers.get("cookie", ""))
        body = 'window.baidu.sug({q:"x",p:false,s:["有没有一个app可以记录单词"]});'
        return httpx.Response(
            200,
            content=body.encode("gb18030"),
            headers={"set-cookie": "sid=should-not-be-resent; Path=/"},
        )

    source = HttpDemandSource(
        key="baidu",
        label="百度",
        settings=cfg.sources["baidu"],
        max_results=10,
        max_retries=0,
        timeout_seconds=8,
        backoff_base_seconds=0,
        backoff_max_seconds=1,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        terms = await source.fetch_seed(client, "有没有一个 App 可以")
        await source.fetch_seed(client, "有没有一个小程序可以")
    assert terms == ["有没有一个app可以记录单词"]
    assert "%E6%9C%89%E6%B2%A1%E6%9C%89" in seen["url"]
    # 即使上游 Set-Cookie，下一次请求也不得回发登录态。
    assert cookies == ["", ""]
    assert "Authorization" not in json.dumps(seen)
