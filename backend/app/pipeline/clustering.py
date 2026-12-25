"""需求簇归簇纯函数（DR-022）：种子锚定贪心聚类。

设计要点（见 docs/design-briefs/DR-022.md §3.1 / §4.1）：
- 边由 SQL 在「同品类 + 同主题 + a.id < b.id」内按余弦相似度算好，纯函数只做确定性归并；
- 每条证据只与既有簇的**锚点**（簇内最小 evidence.id）比较，不与普通成员链式串联：
  A~B、B~C 但 A!~C 时，C 不会并进 A 的簇，避免桥接误合并；
- 不碰数据库、不依赖 numpy，便于单测。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

#: 浮点比较容差：相似度恰好 0.85 时允许因浮点表示略低（0.8499999999）仍算达标。
FLOAT_EPSILON = 1e-9


@dataclass(frozen=True, slots=True)
class EvidencePoint:
    """待归簇的一条证据（只带 ID）。"""

    evidence_id: int


@dataclass(frozen=True, slots=True)
class PairEdge:
    """同组配对边：`a_id < b_id`，`similarity = 1 - 余弦距离`。"""

    a_id: int
    b_id: int
    similarity: float


@dataclass(frozen=True, slots=True)
class ClusterPlan:
    """一个待建草稿簇的计划：锚点（簇内最小证据 ID）与升序成员。"""

    anchor_evidence_id: int
    member_ids: tuple[int, ...]


def is_threshold_met(similarity: float, threshold: float) -> bool:
    """相似度是否达到阈值（含 0.85 边界，带浮点容差）。

    参数:
        similarity: 余弦相似度。
        threshold: 阈值（0..1）。
    返回:
        `similarity >= threshold - FLOAT_EPSILON`。
    """
    return similarity >= threshold - FLOAT_EPSILON


def build_rule_title(theme_name: str, category_name: str, anchor_summary: str | None) -> str:
    """生成非模型占位标题：`主题｜品类｜首条摘要前 20 字`（DR-022 §4.4）。

    参数:
        theme_name: 主题中文名。
        category_name: 品类中文名。
        anchor_summary: 锚点证据的摘要（可为空）。
    返回:
        非空标题；摘要为空时第三段用「（无摘要）」占位。
    """
    snippet = " ".join((anchor_summary or "").split())[:20] or "（无摘要）"
    return f"{theme_name}｜{category_name}｜{snippet}"


def assign_clusters(
    points: Sequence[EvidencePoint],
    edges: Sequence[PairEdge],
    threshold: float,
) -> list[ClusterPlan]:
    """种子锚定贪心归簇（确定性）。

    算法：
    1. `points` 按 `evidence_id` 升序（与传入顺序无关）；
    2. 只保留 `similarity` 达到阈值且两端都是待处理点的边；同一对点有多条边取最大相似度；
    3. 依次处理每条证据：候选簇 = 锚点与该证据有边的既有簇；选相似度最高的簇并入，
       并列时取更早创建的簇（其锚点/簇 ID 更小）；没有候选则新建簇，自己当锚点；
    4. 返回的簇按创建顺序（锚点升序），成员升序。

    参数:
        points: 待归簇证据（可乱序）。
        edges: 同组配对边（`a_id < b_id`；乱序/反向/自环会被容错处理）。
        threshold: 相似度阈值。
    返回:
        `ClusterPlan` 列表；空输入返回空列表。
    """
    ordered: list[int] = sorted({int(p.evidence_id) for p in points})
    point_set = set(ordered)

    # 归一化为 (小 ID, 大 ID) -> 最大相似度；忽略自环、非待处理点、不达标边。
    pair_similarity: dict[tuple[int, int], float] = {}
    for edge in edges:
        a, b = int(edge.a_id), int(edge.b_id)
        if a == b:
            continue
        low, high = (a, b) if a < b else (b, a)
        if low not in point_set or high not in point_set:
            continue
        if not is_threshold_met(float(edge.similarity), threshold):
            continue
        key = (low, high)
        previous: float | None = pair_similarity.get(key)
        if previous is None or float(edge.similarity) > previous:
            pair_similarity[key] = float(edge.similarity)

    # 锚点 -> 已建簇下标（创建顺序即锚点升序）。
    clusters: list[tuple[int, list[int]]] = []
    anchor_to_index: dict[int, int] = {}
    for evidence_id in ordered:
        best_index: int | None = None
        best_similarity = float("-inf")
        for anchor, index in anchor_to_index.items():
            if anchor > evidence_id:
                # 锚点按升序先出现；理论不会发生，防御性跳过。
                continue
            similarity = pair_similarity.get((anchor, evidence_id))
            if similarity is None:
                continue
            # 严格大于才替换：并列时保留下标更小（更早创建）的簇。
            if similarity > best_similarity:
                best_similarity = similarity
                best_index = index
        if best_index is None:
            anchor_to_index[evidence_id] = len(clusters)
            clusters.append((evidence_id, [evidence_id]))
        else:
            clusters[best_index][1].append(evidence_id)

    return [
        ClusterPlan(anchor_evidence_id=anchor, member_ids=tuple(sorted(members)))
        for anchor, members in clusters
    ]
