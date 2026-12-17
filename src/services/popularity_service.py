"""商品热度排行统计服务。

从现有 result_items / price_snapshots 数据计算每个任务（型号）的热度指标，
供 /api/stats/popularity 使用。不新增抓取，纯读库。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from statistics import median

from src.infrastructure.persistence.sqlite_connection import sqlite_connection


def _parse_num(value) -> float | None:
    """'¥9000' / '12' / '暂无' -> float | None"""
    if value is None:
        return None
    text = str(value).replace("¥", "").replace(",", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def _vanish_rate(conn, keyword_slugs: list[str]) -> float | None:
    """最早批次出现、最新批次消失的商品占比（代理售出/下架速度）。"""
    placeholders = ",".join("?" for _ in keyword_slugs)
    runs = [
        row[0]
        for row in conn.execute(
            f"SELECT DISTINCT run_id FROM price_snapshots "
            f"WHERE keyword_slug IN ({placeholders}) ORDER BY snapshot_time",
            keyword_slugs,
        )
    ]
    if len(runs) < 2:
        return None
    first = {
        row[0]
        for row in conn.execute(
            f"SELECT DISTINCT item_id FROM price_snapshots "
            f"WHERE keyword_slug IN ({placeholders}) AND run_id = ?",
            [*keyword_slugs, runs[0]],
        )
    }
    last = {
        row[0]
        for row in conn.execute(
            f"SELECT DISTINCT item_id FROM price_snapshots "
            f"WHERE keyword_slug IN ({placeholders}) AND run_id = ?",
            [*keyword_slugs, runs[-1]],
        )
    }
    if not first:
        return None
    return round(len(first - last) / len(first), 4)


def build_popularity_report(top_items: int = 10) -> dict:
    """按任务（型号）聚合热度指标，按周新增挂牌数降序。"""
    week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d %H:%M")

    with sqlite_connection() as conn:
        task_rows = conn.execute(
            "SELECT task_name FROM result_items GROUP BY task_name ORDER BY task_name"
        ).fetchall()

        tasks = []
        for row in task_rows:
            task_name = row["task_name"]
            items = conn.execute(
                "SELECT raw_json, publish_time, price, item_id, title "
                "FROM result_items WHERE task_name = ? ORDER BY crawl_time",
                (task_name,),
            ).fetchall()

            wants: list[float] = []
            views: list[float] = []
            new_7d = 0
            item_rows = []
            for item in items:
                try:
                    raw = json.loads(item["raw_json"])
                except (json.JSONDecodeError, TypeError):
                    raw = {}
                info = raw.get("商品信息", {})
                want = _parse_num(info.get("“想要”人数"))
                view = _parse_num(info.get("浏览量"))
                if want is not None:
                    wants.append(want)
                if view is not None:
                    views.append(view)
                publish_time = item["publish_time"] or ""
                if publish_time and publish_time >= week_ago:
                    new_7d += 1
                item_rows.append(
                    {
                        "item_id": item["item_id"],
                        "title": item["title"] or info.get("商品标题", ""),
                        "price": item["price"],
                        "want": want,
                        "view": view,
                        "link": info.get("商品链接"),
                    }
                )

            # 价格分布：最新快照批次
            slugs = [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT keyword_slug FROM price_snapshots WHERE task_name = ?",
                    (task_name,),
                )
            ]
            median_price = None
            min_price = None
            if slugs:
                placeholders = ",".join("?" for _ in slugs)
                latest_run = conn.execute(
                    f"SELECT run_id FROM price_snapshots "
                    f"WHERE keyword_slug IN ({placeholders}) "
                    f"ORDER BY snapshot_time DESC LIMIT 1",
                    slugs,
                ).fetchone()
                if latest_run:
                    prices = [
                        row[0]
                        for row in conn.execute(
                            f"SELECT price FROM price_snapshots "
                            f"WHERE keyword_slug IN ({placeholders}) AND run_id = ? "
                            f"AND price > 0",
                            [*slugs, latest_run["run_id"]],
                        )
                    ]
                    if prices:
                        median_price = round(median(prices), 2)
                        min_price = round(min(prices), 2)

            vanish = _vanish_rate(conn, slugs) if slugs else None

            item_rows.sort(key=lambda x: -(x["want"] or 0))
            tasks.append(
                {
                    "task_name": task_name,
                    "item_count": len(items),
                    "new_7d": new_7d,
                    "avg_want": round(sum(wants) / len(wants), 1) if wants else None,
                    "avg_view": round(sum(views) / len(views)) if views else None,
                    "median_price": median_price,
                    "min_price": min_price,
                    "vanish_rate": vanish,
                    "top_items": item_rows[:top_items],
                }
            )

        tasks.sort(key=lambda t: -t["new_7d"])
        return {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "week_ago": week_ago,
            "tasks": tasks,
        }
