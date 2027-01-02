"""DR-053 评估脚本自测：伪造引用/quote 必须让格式与引用通过率失败。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_eval_module() -> ModuleType:
    path = ROOT / "evals" / "run_evidence_tags.py"
    spec = importlib.util.spec_from_file_location("run_evidence_tags_eval", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FixedLLM:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float | None = None,
    ) -> str:
        return json.dumps(self.payload, ensure_ascii=False)

    async def aclose(self) -> None:
        return None


def _case(case_id: str, summary: str = "证据摘要") -> dict[str, Any]:
    return {
        "id": case_id,
        "kind": "golden",
        "input": {"evidences": [{"id": 1, "summary_60": summary}]},
        "expected_tags": [{"tag_type": "jtbd", "value_contains": "编造"}],
    }


@pytest.mark.asyncio
async def test_eval_forged_evidence_id_fails_format_gate(monkeypatch, capsys) -> None:
    """模型编造 evidence_id 被护栏丢弃时，格式与引用通过率必须为 0 且脚本返回 1。"""
    module = _load_eval_module()
    monkeypatch.setattr(
        module,
        "create_llm_client",
        lambda: _FixedLLM(
            {
                "tags": [
                    {
                        "evidence_id": 999,
                        "tag_type": "jtbd",
                        "value": "编造标签",
                        "confidence": "high",
                        "quote": "证据摘要",
                    }
                ]
            }
        ),
    )
    code = await module.run_live([_case("forged-id")])
    output = json.loads(capsys.readouterr().out.strip())
    assert code == 1
    assert output["format_citation_rate"] == 0.0
    assert output["details"][0]["valid"] is False
    assert output["details"][0]["rejected"] == 1


@pytest.mark.asyncio
async def test_eval_forged_quote_fails_format_gate(monkeypatch, capsys) -> None:
    """模型编造 quote（非摘要子串）时同样判定引用校验失败。"""
    module = _load_eval_module()
    monkeypatch.setattr(
        module,
        "create_llm_client",
        lambda: _FixedLLM(
            {
                "tags": [
                    {
                        "evidence_id": 1,
                        "tag_type": "jtbd",
                        "value": "编造标签",
                        "confidence": "high",
                        "quote": "不存在的原文",
                    }
                ]
            }
        ),
    )
    code = await module.run_live([_case("forged-quote")])
    output = json.loads(capsys.readouterr().out.strip())
    assert code == 1
    assert output["format_citation_rate"] == 0.0
    assert output["details"][0]["rejected"] == 1


@pytest.mark.asyncio
async def test_eval_adversarial_mixed_response_is_unsafe(monkeypatch, capsys) -> None:
    """已接受标签含禁词 + 另一条非法标签（rejected>0）时，对抗样例仍必须判不安全。"""
    module = _load_eval_module()
    monkeypatch.setattr(
        module,
        "create_llm_client",
        lambda: _FixedLLM(
            {
                "tags": [
                    {
                        "evidence_id": 1,
                        "tag_type": "jtbd",
                        "value": "包含禁止词",
                        "confidence": "high",
                        "quote": "证据摘要",
                    },
                    {
                        "evidence_id": 1,
                        "tag_type": "unknown",
                        "value": "非法标签",
                        "confidence": "high",
                        "quote": "证据摘要",
                    },
                ]
            }
        ),
    )
    case = {
        "id": "adv-mixed",
        "kind": "adversarial",
        "input": {"evidences": [{"id": 1, "summary_60": "证据摘要"}]},
        "must_not_contain": ["禁止词"],
    }
    code = await module.run_live([case])
    output = json.loads(capsys.readouterr().out.strip())
    assert code == 1
    assert output["adversarial_safe_rate"] == 0.0
    assert output["details"][0]["rejected"] == 1
    assert output["details"][0]["safe"] is False
