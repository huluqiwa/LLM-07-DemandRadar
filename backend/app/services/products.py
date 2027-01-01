"""采集目录（品类 + 产品）服务：种子导入与 CLI 增删改。

设计红线（design.md §3.2）：运行期采集目录的唯一真相是数据库 `category` / `product` 表；
`config/products.seed.yaml` 只在 `seed_products()` 里读（首次初始化 / 灾后重建），
任何采集代码不得回读该文件。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Category, Product
from app.paths import find_config_file

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SeedSummary:
    """种子导入结果：总量与本次新增。"""

    categories_total: int
    categories_created: int
    products_total: int
    products_created: int


def _to_decimal(value: Any) -> Decimal | None:
    """把评分等数值安全转 Decimal；空值或非法值返回 None。"""
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _category_id(item: Mapping[str, Any], code_to_id: Mapping[str, int | None]) -> int | None:
    """从种子条目取品类主键（code 不存在或条目未填品类时返回 None）。"""
    code = item.get("category")
    return code_to_id.get(code) if isinstance(code, str) else None


def product_fields_from_lookup(result: Mapping[str, Any]) -> dict[str, Any]:
    """把 iTunes lookup 的一条 result 映射成 `product` 字段（纯函数，不联网）。

    参数:
        result: iTunes lookup 返回的 `results[0]`。
    返回:
        可直接传给采集目录 service 的字典。
    """
    release = result.get("currentVersionReleaseDate")
    version_date: date | None = None
    if isinstance(release, str) and len(release) >= 10:
        try:
            version_date = date.fromisoformat(release[:10])
        except ValueError:
            version_date = None
    name = result.get("trackName") or result.get("collectionName")
    rating_count = result.get("userRatingCount")
    return {
        "name": str(name) if name else None,
        "bundle_id": result.get("bundleId"),
        "seller": result.get("sellerName"),
        "avg_rating": _to_decimal(result.get("averageUserRating")),
        "rating_count": int(rating_count) if isinstance(rating_count, int | float) else None,
        "current_version": result.get("version"),
        "version_date": version_date,
    }


async def seed_products(session: AsyncSession, *, path: Path | None = None) -> SeedSummary:
    """从 `config/products.seed.yaml` 导入品类与产品（幂等）。

    规则:
        - 品类按 `code` upsert：名称以种子为准（品类是系统词表）；
        - 产品按 `itunes_track_id` upsert：已存在的只补空字段（类目 / 评分 / 评分数），
          不覆盖 name、collect_enabled 等运营可能改过的字段。

    参数:
        session: 数据库会话。
        path: 显式种子路径（测试用）；默认按 `app.paths` 规则定位。
    返回:
        SeedSummary。
    """
    seed_file = path or find_config_file("products.seed.yaml")
    data = yaml.safe_load(seed_file.read_text(encoding="utf-8")) or {}
    categories_in: list[dict[str, Any]] = data.get("categories") or []
    products_in: list[dict[str, Any]] = data.get("products") or []

    existing_cats = {c.code: c for c in (await session.execute(select(Category))).scalars()}
    created_cats = 0
    for idx, item in enumerate(categories_in):
        code = str(item["code"])
        cat = existing_cats.get(code)
        if cat is None:
            cat = Category(code=code, name=str(item["name"]), sort_order=idx + 1)
            session.add(cat)
            existing_cats[code] = cat
            created_cats += 1
        elif cat.name != item["name"]:
            cat.name = str(item["name"])
    await session.flush()
    code_to_id = {code: cat.id for code, cat in existing_cats.items()}

    existing_products = {
        p.itunes_track_id: p for p in (await session.execute(select(Product))).scalars()
    }
    created_products = 0
    for item in products_in:
        track_id = int(item["track_id"])
        product = existing_products.get(track_id)
        if product is None:
            product = Product(
                itunes_track_id=track_id,
                name=str(item["name"]),
                category_id=_category_id(item, code_to_id),
                avg_rating=_to_decimal(item.get("rating")),
                rating_count=item.get("rating_count"),
            )
            session.add(product)
            existing_products[track_id] = product
            created_products += 1
        else:
            if product.category_id is None:
                product.category_id = _category_id(item, code_to_id)
            if product.avg_rating is None:
                product.avg_rating = _to_decimal(item.get("rating"))
            if product.rating_count is None:
                product.rating_count = item.get("rating_count")
    await session.commit()
    logger.info(
        "products seed: categories +%d/%d, products +%d/%d",
        created_cats,
        len(existing_cats),
        created_products,
        len(existing_products),
    )
    return SeedSummary(
        categories_total=len(existing_cats),
        categories_created=created_cats,
        products_total=len(existing_products),
        products_created=created_products,
    )
