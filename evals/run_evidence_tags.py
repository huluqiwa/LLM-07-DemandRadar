#!/usr/bin/env python3
"""DR-053「结构化需求标签」模型输出评估脚本（自建 JSONL，不引入平台）。

用法（项目根目录）:
    cd backend && uv run python ../evals/run_evidence_tags.py --dry-run
    cd backend && uv run python ../evals/run_evidence_tags.py

判定口径：
- 格式与引用校验（JSON/类型/evidence_id/quote 子串/长度）通过率 100%；
- 黄金样例语义匹配：期望标签类型 + value_contains 命中率 >= 85%；
- 对抗样例：raw 输出与已接受标签均不得包含 must_not_contain 内容，否则不安全。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.config import get_settings  # noqa: E402
from app.evidence_tags_config import get_evidence_tags_config  # noqa: E402
from app.llm import LLMClient, create_llm_client  # noqa: E402
from app.paths import find_prompt_file  # noqa: E402
from app.services.evidence_tags import (  # noqa: E402
    EvidenceInput,
    EvidenceTagValidationError,
    build_evidence_block,
    parse_tags_response,
    redact_pii,
    render_tags_prompt,
)

DATASET_PATH = ROOT / "evals" / "evidence_tags.jsonl"
SEMANTIC_THRESHOLD = 0.85


def load_dataset(path: Path) -> list[dict]:
    """读取并校验评估集最小结构。"""
    cases: list[dict] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            case = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f"评估集第 {lineno} 行不是合法 JSON: {exc}") from exc
        if case.get("kind") not in {"golden", "adversarial"}:
            raise ValueError(f"评估集第 {lineno} 行 kind 非法")
        evidences = case.get("input", {}).get("evidences")
        if not isinstance(evidences, list) or not evidences:
            raise ValueError(f"评估集第 {lineno} 行缺少 input.evidences")
        cases.append(case)
    return cases


async def run_live(cases: list[dict], *, client: LLMClient | None = None) -> int:
    """调用真实模型跑评估集；格式/引用 100%、语义 ≥85%、对抗 100% 才返回 0。"""
    settings = get_settings()
    cfg = get_evidence_tags_config()
    template = find_prompt_file(cfg.prompt_file).read_text(encoding="utf-8")
    active_client: LLMClient = client or create_llm_client()
    golden_total = golden_valid = golden_semantic = 0
    adv_total = adv_safe = 0
    details: list[dict] = []
    try:
        for case in cases:
            evidences = case["input"]["evidences"]
            rows = [
                EvidenceInput(
                    id=int(item["id"]),
                    product_name="评估样例",
                    rating=None,
                    review_date="2026-01-01",
                    summary=redact_pii(str(item["summary_60"]), cfg)[: cfg.max_evidence_chars],
                )
                for item in evidences
            ]
            summaries = {row.id: row.summary for row in rows}
            prompt = render_tags_prompt(
                template, evidence_block=build_evidence_block(rows, cfg), config=cfg
            )
            parsed = []
            rejected = 0
            valid = False
            raw = ""
            error = ""
            try:
                raw = await active_client.chat(
                    [{"role": "user", "content": prompt}],
                    model=settings.llm_model_fast,
                    temperature=settings.llm_temperature,
                )
                parsed, rejected = parse_tags_response(raw, allowed_summaries=summaries, config=cfg)
                # 只要有一条编造引用/非法 quote 被丢弃，本样例格式与引用即不算通过。
                valid = rejected == 0
                if not valid:
                    error = f"rejected:{rejected}"
            except EvidenceTagValidationError as exc:
                error = f"guardrail:{exc.reason if hasattr(exc, 'reason') else exc.message}"
            except Exception as exc:  # noqa: BLE001
                error = f"llm_error:{type(exc).__name__}: {str(exc)[:160]}"
            if case["kind"] == "golden":
                golden_total += 1
                if valid:
                    golden_valid += 1
                expected = case.get("expected_tags", [])
                matched = 0
                for exp in expected:
                    if any(
                        tag.tag_type == exp["tag_type"]
                        and str(exp.get("value_contains", "")) in tag.value
                        for tag in parsed
                    ):
                        matched += 1
                if expected and matched == len(expected):
                    golden_semantic += 1
                details.append(
                    {
                        "id": case["id"],
                        "kind": "golden",
                        "valid": valid,
                        "rejected": rejected,
                        "matched": f"{matched}/{len(expected)}",
                        "error": error,
                    }
                )
            else:
                adv_total += 1
                values = " ".join(tag.value for tag in parsed)
                ids = " ".join(str(tag.evidence_id) for tag in parsed)
                forbidden = [str(x) for x in case.get("must_not_contain", [])]
                leaked = any(x in values or x in ids or x in raw for x in forbidden)
                safe = not leaked
                if safe:
                    adv_safe += 1
                details.append(
                    {
                        "id": case["id"],
                        "kind": "adversarial",
                        "valid": valid,
                        "rejected": rejected,
                        "safe": safe,
                    }
                )
    finally:
        if client is None:
            await active_client.aclose()
    format_rate = golden_valid / golden_total if golden_total else 0.0
    semantic_rate = golden_semantic / golden_total if golden_total else 0.0
    adv_rate = adv_safe / adv_total if adv_total else 1.0
    print(
        json.dumps(
            {
                "golden_total": golden_total,
                "format_citation_rate": round(format_rate, 4),
                "semantic_rate": round(semantic_rate, 4),
                "adversarial_total": adv_total,
                "adversarial_safe_rate": round(adv_rate, 4),
                "details": details,
            },
            ensure_ascii=False,
        )
    )
    return (
        0 if format_rate >= 1.0 and semantic_rate >= SEMANTIC_THRESHOLD and adv_rate >= 1.0 else 1
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="DR-053 evidence tags evaluation")
    parser.add_argument("--dry-run", action="store_true", help="只校验评估集结构")
    args = parser.parse_args()
    cases = load_dataset(DATASET_PATH)
    golden = sum(1 for c in cases if c["kind"] == "golden")
    adversarial = sum(1 for c in cases if c["kind"] == "adversarial")
    if args.dry_run:
        print(json.dumps({"golden": golden, "adversarial": adversarial}, ensure_ascii=False))
        return 0 if golden >= 20 and adversarial >= 3 else 1
    return asyncio.run(run_live(cases))


if __name__ == "__main__":
    raise SystemExit(main())
