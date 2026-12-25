"""LLM 客户端与“一句话定义”解析/护栏的单元测试（httpx.MockTransport，不连真实模型）。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.llm import LLMError, OpenAICompatibleClient, append_trace_line
from app.paths import find_prompt_file
from app.pipeline.one_liner import (
    OneLinerValidationError,
    build_evidence_snippets,
    format_evidence_block,
    normalize_summary,
    parse_one_liner_response,
    render_one_liner_prompt,
)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """重试退避不真等。"""

    async def _noop(_: float) -> None:
        return None

    monkeypatch.setattr("app.llm.asyncio.sleep", _noop)


def _make_client(handler, *, max_retries: int = 2) -> OpenAICompatibleClient:
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatibleClient(
        api_key="test-key",
        base_url="http://llm.test/v1/",
        default_model="fast-model",
        default_temperature=0.2,
        timeout_seconds=5.0,
        max_retries=max_retries,
        backoff_base_seconds=0.001,
        backoff_max_seconds=0.002,
        client=http_client,
    )


# ------------------------------------------------------------------ OpenAI 兼容客户端


async def test_chat_posts_expected_body_and_parses_content() -> None:
    """POST {base}/chat/completions，带 Bearer 头与模型/温度；返回助手文本。"""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.read().decode("utf-8"))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": '{"ok": true}'}}]},
        )

    client = _make_client(handler)
    content = await client.chat([{"role": "user", "content": "你好"}])
    assert content == '{"ok": true}'
    assert seen["url"] == "http://llm.test/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"] == {
        "model": "fast-model",
        "messages": [{"role": "user", "content": "你好"}],
        "temperature": 0.2,
    }
    await client.aclose()


async def test_chat_retries_5xx_then_succeeds() -> None:
    """503 可重试，第二次 200 成功；总请求 2 次。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    client = _make_client(handler)
    assert await client.chat([{"role": "user", "content": "x"}]) == "ok"
    assert calls == 2
    await client.aclose()


async def test_chat_does_not_retry_non_retryable_4xx() -> None:
    """400 属非法请求，不重试，直接 LLMError。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": "bad"})

    client = _make_client(handler)
    with pytest.raises(LLMError, match="400"):
        await client.chat([{"role": "user", "content": "x"}])
    assert calls == 1
    await client.aclose()


async def test_chat_exhausted_retries_and_malformed_response_raise_llm_error() -> None:
    """重试耗尽 / 结构异常都抛 LLMError，错误消息不含 API Key。"""

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client = _make_client(timeout_handler, max_retries=1)
    with pytest.raises(LLMError, match="retries exhausted") as exc_info:
        await client.chat([{"role": "user", "content": "x"}])
    assert "test-key" not in str(exc_info.value)
    await client.aclose()

    bad = _make_client(lambda request: httpx.Response(200, json={"choices": []}))
    with pytest.raises(LLMError, match="missing choices"):
        await bad.chat([{"role": "user", "content": "x"}])
    await bad.aclose()


# ------------------------------------------------------------------ 摘要拼装 / 提示词


def test_build_evidence_snippets_respects_count_and_char_limits() -> None:
    """最多 8 条、总长 ≤800，摘要折叠空白并截断到 60 字；超长条目跳过。"""
    evidences = [(i, f"第{i}条 " + "很长的抱怨" * 20) for i in range(1, 13)]
    snippets = build_evidence_snippets(evidences, max_evidence=8, max_input_chars=800)
    assert len(snippets) == 8
    assert [s.evidence_id for s in snippets] == list(range(1, 9))
    assert all(len(s.summary) <= 60 for s in snippets)
    block = format_evidence_block(snippets)
    assert len(block) <= 800
    assert block.splitlines()[0].startswith("[E1] ")


def test_build_evidence_snippets_skips_empty_and_too_big_for_budget() -> None:
    """空摘要跳过；剩余预算不足的条目跳过，不截断出半条。"""
    snippets = build_evidence_snippets(
        [(1, None), (2, "   "), (3, "正常摘要"), (4, "x" * 60)],
        max_evidence=8,
        max_input_chars=20,
    )
    assert [s.evidence_id for s in snippets] == [3]
    assert normalize_summary(" a\n b\tc ") == "a b c"


def test_prompt_render_is_single_pass_and_avoids_format_collision() -> None:
    """模板中 JSON 花括号不被解析；恶意占位符内容不会被二次替换。"""
    template = '{"one_liner": "x"} 主题={theme} 品类={category} 上限={max_chars}\n{evidence_block}'
    rendered = render_one_liner_prompt(
        template,
        theme="广告{category}",
        category="工具",
        evidence_block="[E1] 摘要",
        max_chars=60,
    )
    assert '{"one_liner": "x"}' in rendered
    assert "主题=广告{category}" in rendered
    assert "品类=工具" in rendered
    assert "上限=60" in rendered
    assert "[E1] 摘要" in rendered


def test_repo_prompt_has_required_placeholders() -> None:
    """仓库 prompts/cluster_one_liner.md 存在且含四个占位符与 JSON 约束。"""
    text = find_prompt_file("cluster_one_liner.md").read_text(encoding="utf-8")
    for token in ("{theme}", "{category}", "{evidence_block}", "{max_chars}"):
        assert token in text
    assert "evidence_ids" in text and "JSON" in text


# ------------------------------------------------------------------ 输出解析与护栏


def test_parse_valid_json_with_and_without_fence() -> None:
    """裸 JSON / Markdown 围栏 / 前后带说明都能解析；ID 去重保序。"""
    raw = '{"one_liner": "开屏广告太频繁，用户希望减少干扰", "evidence_ids": [101, 102, 101]}'
    cand = parse_one_liner_response(raw, allowed_evidence_ids=[101, 102], max_chars=60)
    assert cand.one_liner == "开屏广告太频繁，用户希望减少干扰"
    assert cand.evidence_ids == (101, 102)

    fenced = f"```json\n{raw}\n```"
    assert parse_one_liner_response(fenced, allowed_evidence_ids=[101, 102], max_chars=60).one_liner
    prefixed = f"结论如下：\n{raw}\n请查收"
    assert parse_one_liner_response(
        prefixed, allowed_evidence_ids=[101, 102], max_chars=60
    ).one_liner


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("不是 JSON", "invalid_json"),
        ("[1,2,3]", "invalid_json"),
        ('{"one_liner": "  ", "evidence_ids": [1]}', "missing_one_liner"),
        ('{"evidence_ids": [1]}', "missing_one_liner"),
        ('{"one_liner": "' + "超" * 61 + '", "evidence_ids": [1]}', "one_liner_too_long"),
        ('{"one_liner": "<script>alert(1)</script>", "evidence_ids": [1]}', "forbidden_content"),
        ('{"one_liner": "点击 javascript:alert(1)", "evidence_ids": [1]}', "forbidden_content"),
        ('{"one_liner": "正常", "evidence_ids": []}', "invalid_evidence_ids"),
        ('{"one_liner": "正常", "evidence_ids": [1, "2"]}', "invalid_evidence_ids"),
        ('{"one_liner": "正常", "evidence_ids": [true]}', "invalid_evidence_ids"),
        ('{"one_liner": "正常", "evidence_ids": [999]}', "citation_not_member"),
    ],
)
def test_parse_rejects_invalid_outputs_with_stable_reason(content: str, reason: str) -> None:
    """空/超长/HTML/伪造或非本簇证据 ID 一律拒绝，并给出稳定原因码。"""
    with pytest.raises(OneLinerValidationError) as exc_info:
        parse_one_liner_response(content, allowed_evidence_ids=[1, 2], max_chars=60)
    assert exc_info.value.reason == reason


def test_parse_accepts_exactly_max_chars() -> None:
    """恰好 max_chars 个字符允许通过。"""
    raw = json.dumps({"one_liner": "好" * 60, "evidence_ids": [1]}, ensure_ascii=False)
    assert (
        len(parse_one_liner_response(raw, allowed_evidence_ids=[1], max_chars=60).one_liner) == 60
    )


def test_append_trace_line_creates_parent_and_appends_jsonl(tmp_path: Path) -> None:
    """trace 日志自动建目录、逐行追加、中文不转义。"""
    path = tmp_path / "nested" / "llm_calls.jsonl"
    append_trace_line(path, {"trace_id": "t1", "output": "中文"})
    append_trace_line(path, {"trace_id": "t2", "output": "第二行"})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {"trace_id": "t1", "output": "中文"}
    assert json.loads(lines[1])["trace_id"] == "t2"
