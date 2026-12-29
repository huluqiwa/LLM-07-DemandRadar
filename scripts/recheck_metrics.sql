-- DR-023 指标纯 SQL 复算脚本（GWT-5）。
--
-- 用途：不经过 Python 公式，直接用 SQL 按 docs/design.md §4 口径复算
--   product scope：每个「产品 × 主题」的 gap_score；
--   cluster scope：每个草稿簇（draft）的加权 gap_score
--     （已发布簇的数字在发布时冻结，每日任务不再改写，故不参与复算；D17-P4）。
-- 用法：
--   psql "$DATABASE_URL" -f scripts/recheck_metrics.sql
--   或在当前会话先 `SET metrics.cutoff = 'YYYY-MM-DD';` 指定数据截止日；
--   不设置时自动取 max(evidence.review_date)。
-- 注意：本脚本的口径参数须与 config/metrics.yaml 保持一致（默认值：窗口 30 日、
--   rating<=3、volume_divisor=3、半衰期 14 天、unresolved=1）；改配置后同步改此处。

WITH params AS (
    SELECT
        COALESCE(
            NULLIF(current_setting('metrics.cutoff', true), ''),
            (SELECT max(review_date)::text FROM evidence)
        )::date AS cutoff,
        30 AS window_days,
        3 AS negative_max_rating,
        3.0::numeric AS volume_divisor,
        14.0::numeric AS half_life,
        1.0::numeric AS unresolved
),
neg_tot AS (
    SELECT e.product_id, count(*) AS neg_30d
    FROM evidence e CROSS JOIN params p
    WHERE e.rating IS NOT NULL
      AND e.rating <= p.negative_max_rating
      AND e.review_date BETWEEN p.cutoff - (p.window_days - 1) AND p.cutoff
    GROUP BY e.product_id
),
theme_counts AS (
    SELECT
        e.product_id,
        e.theme_id,
        count(*) AS cnt_30d,
        max(e.review_date) AS last_evidence_date
    FROM evidence e CROSS JOIN params p
    WHERE e.rating IS NOT NULL
      AND e.rating <= p.negative_max_rating
      AND e.theme_id IS NOT NULL
      AND e.review_date BETWEEN p.cutoff - (p.window_days - 1) AND p.cutoff
    GROUP BY e.product_id, e.theme_id
),
product_scores AS (
    SELECT
        tc.product_id,
        tc.theme_id,
        round(
            100::numeric
            * tc.cnt_30d::numeric / nt.neg_30d::numeric
            * LEAST(
                1::numeric,
                log(10::numeric, (1 + tc.cnt_30d)::numeric) / p.volume_divisor
            )
            * power(
                0.5::numeric,
                (p.cutoff - tc.last_evidence_date)::numeric / p.half_life
            )
            * p.unresolved,
            2
        ) AS gap_score
    FROM theme_counts tc
    JOIN neg_tot nt ON nt.product_id = tc.product_id
    CROSS JOIN params p
    WHERE nt.neg_30d > 0
),
active_cluster_members AS (
    SELECT ce.cluster_id, e.product_id, count(*) AS weight
    FROM cluster_evidence ce
    JOIN evidence e ON e.id = ce.evidence_id
    JOIN cluster c ON c.id = ce.cluster_id
    WHERE c.status = 'draft'
    GROUP BY ce.cluster_id, e.product_id
),
cluster_weights AS (
    SELECT m.cluster_id, c.theme_id, m.product_id, m.weight
    FROM active_cluster_members m
    JOIN cluster c ON c.id = m.cluster_id
    WHERE c.theme_id IS NOT NULL
),
cluster_scores AS (
    SELECT
        w.cluster_id,
        w.theme_id,
        round(
            sum(COALESCE(ps.gap_score, 0::numeric) * w.weight) / sum(w.weight),
            2
        ) AS gap_score
    FROM cluster_weights w
    LEFT JOIN product_scores ps
      ON ps.product_id = w.product_id
     AND ps.theme_id = w.theme_id
    GROUP BY w.cluster_id, w.theme_id
)
SELECT 'product'::text AS scope, ps.product_id AS scope_id, ps.theme_id AS sub_id, ps.gap_score
FROM product_scores ps
UNION ALL
SELECT 'cluster'::text AS scope, cs.cluster_id AS scope_id, cs.theme_id AS sub_id, cs.gap_score
FROM cluster_scores cs
ORDER BY scope, scope_id, sub_id NULLS LAST;