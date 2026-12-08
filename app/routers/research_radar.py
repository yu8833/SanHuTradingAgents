"""研报雷达 API 路由。

- GET  /api/vibe/research-radar          榜单（个股/行业/宏观）
- GET  /api/vibe/research-radar/detail   详情（东财 + Tushare 交叉 + 一致预期）
- POST /api/vibe/research-radar/refresh  强制刷新（需登录，5 分钟防抖）
"""

import logging

from fastapi import APIRouter, Depends, HTTPException

from app.core.response import ok
from app.routers.vibe_research import get_optional_current_user
from app.services import research_radar_service as svc

router = APIRouter(prefix="/api/vibe/research-radar", tags=["research-radar"])
logger = logging.getLogger("webapi")


@router.get("")
async def research_radar(
    scope: str = "stock",
    window: int = 3,
    industry: str = "",
    tag: str = "all",
    limit: int = 30,
    current_user: dict = Depends(get_optional_current_user),
):
    """研报价值榜：按 scope 分个股/行业/宏观，按价值分排序。"""
    try:
        data = await svc.get_research_radar(scope, window, industry, tag, limit)
    except Exception as e:
        logger.error(f"研报雷达异常: {e}", exc_info=True)
        data = svc.empty_response(scope, window)
    return ok(data)


@router.get("/detail")
async def research_report_detail(
    info_code: str = "",
    code: str = "",
    date: str = "",
    org: str = "",
    current_user: dict = Depends(get_optional_current_user),
):
    """研报详情：东财字段 + Tushare 指标交叉 + 同花顺一致预期（按需）。"""
    try:
        data = await svc.get_report_detail(info_code, code, date, org)
    except Exception as e:
        logger.error(f"研报详情异常: {info_code}/{code} - {e}", exc_info=True)
        data = {"info_code": info_code, "item": None, "tushare": None,
                "tushare_list": [], "consensus": [], "source_status": {"tushare": "unavailable"}}
    return ok(data)


@router.post("/refresh")
async def research_radar_refresh(
    scope: str = "stock",
    current_user: dict = Depends(get_optional_current_user),
):
    """强制重建研报雷达缓存（需登录；5 分钟内重复请求返回上次结果）。"""
    if current_user.get("is_guest"):
        raise HTTPException(status_code=401, detail="请先登录后再刷新研报雷达")
    try:
        data = await svc.refresh_research_radar(scope)
    except Exception as e:
        logger.error(f"研报雷达刷新失败: {e}", exc_info=True)
        raise HTTPException(status_code=503, detail="刷新失败，请稍后重试")
    return ok(data)
