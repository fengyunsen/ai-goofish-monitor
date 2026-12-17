"""热度排行统计路由。"""
from fastapi import APIRouter, HTTPException, Query

from src.services.popularity_service import build_popularity_report

router = APIRouter(prefix="/api/stats", tags=["stats"])


@router.get("/popularity")
async def get_popularity(top_items: int = Query(default=10, ge=0, le=50)):
    try:
        return build_popularity_report(top_items=top_items)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"生成热度统计失败: {exc}")
