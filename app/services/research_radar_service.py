"""研报雷达数据层 —— 东财研报发现 + Tushare 指标交叉 + 价值评分排序。

设计文档：docs/features/RESEARCH_RADAR_DESIGN.md

数据分工：
- 东财 reportapi：研报发现（个股/行业/宏观）+ PDF 原文链接
- Tushare report_rc：每日全市场快照（目标价/EPS），只落库；请求链路只读库，绝不在线调用
- AKShare 一致预期：详情抽屉按需拉取

合规：只做信息归集与排序，不复制研报正文、不估算缺失值、不给买卖建议。
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from app.services import vibe_astock as astock
from app.services.cache_layer import cached, get_cache, set_cache
from app.utils.timezone import now_tz

logger = logging.getLogger("webapi")

# 范围 → 东财 qType
SCOPE_QTYPE = {"stock": 0, "industry": 1, "macro": 2}
# 各范围历史抓取窗口（天）与最大翻页数
SCOPE_HISTORY_DAYS = {"stock": 90, "industry": 7, "macro": 14}
SCOPE_MAX_PAGES = {"stock": 12, "industry": 8, "macro": 8}

REPORT_API = "https://reportapi.eastmoney.com/report/list"
METRICS_COLLECTION = "research_report_metrics"
_CACHE_KEY = "vibe:research_radar:{scope}"

# 定期跟踪类研报：个股榜剔除，避免周报/晨报淹没真正有价值的深度报告
_REGULAR_TRACK_WORDS = ("周报", "晨报", "早报", "日报", "晨会", "会议纪要")
# 宏观榜噪声：晨会/晨报等每日跟踪类，直接剔除
_MACRO_NOISE = ("晨会", "晨报", "早报", "日报")

# 评级标准化关键字（按“先具体后宽泛”排列，命中即返回）
_RATING_RULES = [
    ("强烈推荐", 5), ("强烈买入", 5), ("买入", 5), ("强推", 5), ("首选", 5),
    ("谨慎推荐", 4), ("谨慎增持", 4), ("增持", 4), ("优于大市", 4), ("跑赢行业", 4), ("跑赢大市", 4),
    ("中性", 3), ("持有", 3), ("同步大市", 3), ("观望", 3),
    ("减持", 2), ("弱于大市", 2), ("跑输行业", 2), ("跑输大市", 2),
    ("卖出", 1),
    ("推荐", 5),
]

# 头部券商（行业研报“机构层级”加权，仅作排序启发，不代表观点权重）
_TOP_BROKERS = {
    "中信证券", "中金公司", "华泰证券", "国泰君安", "国泰海通", "招商证券", "广发证券",
    "中信建投", "海通证券", "申万宏源", "中国银河", "国信证券", "东方证券", "兴业证券",
    "长江证券", "光大证券", "民生证券", "天风证券", "东吴证券", "华创证券", "开源证券",
    "浙商证券", "中泰证券", "国金证券", "西部证券", "华西证券", "国盛证券", "德邦证券",
}

# refresh 单飞防抖（每 scope 5 分钟内不重复重建）
_refresh_at: dict[str, float] = {}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _to_float(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if (isinstance(v, float) and math.isnan(v)) else float(v)
    s = str(v).strip().replace(",", "")
    if s in ("", "-", "--", "None", "null", "nan"):
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _to_int(v) -> int | None:
    f = _to_float(v)
    return int(f) if f is not None else None


def _py(v):
    """把 numpy / pandas 标量归一成可 JSON / BSON 序列化的 Python 原生值。"""
    if v is None:
        return None
    if hasattr(v, "item"):
        try:
            v = v.item()
        except Exception:
            pass
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _norm_date(v) -> str | None:
    """日期归一为 YYYY-MM-DD（兼容 20261205 / 2026-12-05 00:00:00 / 2026/12/05）。"""
    s = str(v or "").strip()
    if not s:
        return None
    s = s.replace("/", "-")
    if len(s) >= 10 and s[4] == "-":
        return s[:10]
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s[:10] if len(s) >= 10 else s


def _parse_date(v) -> date | None:
    s = _norm_date(v)
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _days_since(pub: str | None, today: date) -> int | None:
    d = _parse_date(pub)
    if d is None:
        return None
    return (today - d).days


def _norm_org(v) -> str:
    s = re.sub(r"\s+", "", str(v or ""))
    # 去掉 (香港)/(中国) 等括注，避免与东财简称对不上
    s = re.sub(r"[（(].*?[）)]", "", s)
    for suf in ("股份有限公司", "有限责任公司", "有限公司"):
        s = s.replace(suf, "")
    # 去掉「研究/研究院/研究所」后缀（如 申万宏源研究 → 申万宏源）
    for suf in ("研究院", "研究所", "研究"):
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    # 东财 orgSName 常省略「证券」后缀，Tushare org_name 常带；统一去掉尾部「证券」
    if s.endswith("证券"):
        s = s[:-2]
    return s


def _split_analysts(v) -> list[str]:
    s = str(v or "").strip()
    if not s:
        return []
    parts = re.split(r"[,，、;；/]+", s)
    return [p.strip() for p in parts if p.strip()]


def _industry_of(r: dict) -> str:
    return str(r.get("indvInduName") or r.get("industryName") or r.get("industry") or "").strip()


def _row_key(r: dict) -> str:
    return str(r.get("infoCode") or id(r))


def _norm_rating(raw) -> int | None:
    s = str(raw or "").strip()
    if not s:
        return None
    low = s.lower()
    for kw, lv in _RATING_RULES:
        if kw in s or kw in low:
            return lv
    return None


def _rating_change(cur_raw, prev_raw) -> str:
    """首次 / 上调 / 维持 / 下调 / 未知（不依赖东财 ratingChange 字段）。"""
    if not str(cur_raw or "").strip():
        return "unknown"
    cur = _norm_rating(cur_raw)
    if cur is None:
        return "unknown"
    if not str(prev_raw or "").strip():
        return "first"
    prev = _norm_rating(prev_raw)
    if prev is None:
        return "unknown"
    if cur > prev:
        return "upgrade"
    if cur < prev:
        return "downgrade"
    return "maintain"


def _grade(score: int | None) -> str | None:
    if score is None:
        return None
    if score >= 80:
        return "S"
    if score >= 65:
        return "A"
    if score >= 50:
        return "B"
    return "C"


# ---------------------------------------------------------------------------
# 东财研报抓取
# ---------------------------------------------------------------------------

def _fetch_reports(qtype: int, days: int, max_pages: int) -> list[dict]:
    """按 qType 抓研报；全部页失败时抛错，供上层降级到旧缓存。"""
    end = now_tz().date()
    begin = end - timedelta(days=days)
    headers = {"User-Agent": astock.UA, "Referer": "https://data.eastmoney.com/"}
    rows: list[dict] = []
    failed = 0
    for page in range(1, max_pages + 1):
        params = {
            "industryCode": "*", "pageSize": "100", "industry": "*",
            "rating": "*", "ratingChange": "*",
            "beginTime": begin.isoformat(), "endTime": end.isoformat(),
            "pageNo": str(page), "fields": "", "qType": str(qtype),
            "orgCode": "", "code": "", "rcode": "",
        }
        try:
            resp = astock.em_get(REPORT_API, params=params, headers=headers, timeout=20)
            data = resp.json()
        except Exception as e:
            failed += 1
            logger.warning(f"研报抓取失败 qType={qtype} page={page}: {type(e).__name__}: {e}")
            continue
        batch = data.get("data") or []
        if not batch:
            break
        rows.extend(batch)
        total_page = _to_int(data.get("TotalPage")) or 1
        if page >= total_page:
            break
    if not rows and failed:
        raise RuntimeError(f"研报抓取失败（qType={qtype}，失败页 {failed}）")
    return rows


def _valid_stock_rows(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        title = str(r.get("title") or "").strip()
        org = str(r.get("orgSName") or r.get("orgName") or "").strip()
        code = str(r.get("stockCode") or "").strip()
        if not title or not org or not code:
            continue
        if any(k in title for k in _REGULAR_TRACK_WORDS):
            continue
        out.append(r)
    return out


def _valid_industry_rows(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        if not str(r.get("title") or "").strip():
            continue
        if not str(r.get("orgSName") or r.get("orgName") or "").strip():
            continue
        out.append(r)
    return out


def _dedupe(rows: list[dict]) -> list[dict]:
    """同股票 + 同券商 + 标题相似度 >0.9 只保留最新一篇。"""
    grouped: dict[tuple, list[dict]] = {}
    for r in rows:
        key = (str(r.get("stockCode") or ""), _norm_org(r.get("orgSName") or r.get("orgName")))
        grouped.setdefault(key, []).append(r)
    kept: list[dict] = []
    for group in grouped.values():
        group.sort(key=lambda x: _norm_date(x.get("publishDate")) or "", reverse=True)
        chosen_titles: list[str] = []
        for r in group:
            title = str(r.get("title") or "")
            if any(SequenceMatcher(None, title, t).ratio() > 0.9 for t in chosen_titles):
                continue
            chosen_titles.append(title)
            kept.append(r)
    return kept


def _eps_change_map(rows: list[dict]) -> dict[str, float]:
    """同机构上一次报告的当年 EPS 对比，返回 {行键: 变化百分比}；无历史不猜测。"""
    asc = sorted(rows, key=lambda x: _norm_date(x.get("publishDate")) or "")
    prev: dict[tuple, float] = {}
    out: dict[str, float] = {}
    for r in asc:
        key = (str(r.get("stockCode") or ""), _norm_org(r.get("orgSName") or r.get("orgName")))
        eps = _to_float(r.get("predictThisYearEps"))
        if eps is None:
            continue
        old = prev.get(key)
        if old:
            out[_row_key(r)] = (eps - old) / abs(old) * 100
        prev[key] = eps
    return out


def _target_price_from_em(r: dict) -> float | None:
    hi = _to_float(r.get("indvAimPriceT"))
    lo = _to_float(r.get("indvAimPriceL"))
    if hi and lo:
        return round((hi + lo) / 2, 2)
    return hi or lo


def _rec_target(rec: dict) -> float | None:
    mx = _to_float(rec.get("max_price"))
    mn = _to_float(rec.get("min_price"))
    if mx and mn:
        return round((mx + mn) / 2, 2)
    return mx or mn


def _tushare_target(r: dict, index: dict) -> float | None:
    code = str(r.get("stockCode") or "")
    d = _norm_date(r.get("publishDate"))
    org = _norm_org(r.get("orgSName") or r.get("orgName"))
    rec = index.get((code, d, org))
    return _rec_target(rec) if rec else None


def _fetch_prices(codes: set[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    clean = [c for c in codes if c]
    for i in range(0, len(clean), 50):
        chunk = clean[i:i + 50]
        try:
            quotes = astock.tencent_quote(chunk)
            for code, q in quotes.items():
                price = q.get("price")
                if price:
                    out[code] = price
        except Exception as e:
            logger.warning(f"研报目标价行情补全失败: {type(e).__name__}: {e}")
    return out


def _make_item(r: dict, target: float | None, price: float | None) -> dict:
    info = str(r.get("infoCode") or "")
    rating = str(r.get("emRatingName") or "").strip() or None
    prev = str(r.get("lastEmRatingName") or "").strip() or None
    upside = round((target / price - 1) * 100, 1) if (target and price and price > 0) else None
    return {
        "info_code": info,
        "title": str(r.get("title") or "").strip(),
        "stock_code": str(r.get("stockCode") or "").strip(),
        "stock_name": str(r.get("stockName") or "").strip(),
        "industry": _industry_of(r),
        "org": str(r.get("orgSName") or r.get("orgName") or "").strip(),
        "analysts": _split_analysts(r.get("researcher")),
        "publish_date": _norm_date(r.get("publishDate")) or "",
        "rating": rating,
        "rating_prev": prev,
        "rating_change": _rating_change(rating, prev),
        "target_price": target,
        "current_price": price,
        "upside_pct": upside,
        "eps_forecast": {
            "y1": _to_float(r.get("predictThisYearEps")),
            "y2": _to_float(r.get("predictNextYearEps")),
            "y3": _to_float(r.get("predictNextTwoYearEps")),
        },
        "eps_period": None,
        "pages": _to_int(r.get("attachPages")),
        "source": "eastmoney",
        "score": None,
        "grade": None,
        "factors": {},
        "reasons": [],
        "pdf_url": astock.pdf_url(info) if info else "",
    }


def _make_tushare_item(rec: dict, code: str, d: str, target: float,
                       price: float | None) -> dict:
    """把 Tushare report_rc 记录转成榜单条目（补充发现源，无东财原文）。"""
    rating = str(rec.get("rating") or "").strip() or None
    eps = _to_float(rec.get("eps"))
    upside = round((target / price - 1) * 100, 1) if (price and price > 0) else None
    return {
        "info_code": "",
        "title": str(rec.get("report_title") or "").strip(),
        "stock_code": code,
        "stock_name": str(rec.get("name") or "").strip(),
        "industry": "",
        "org": str(rec.get("org_name") or "").strip(),
        "analysts": _split_analysts(rec.get("author_name")),
        "publish_date": d or "",
        "rating": rating,
        "rating_prev": None,
        # Tushare 快照无上次评级，不能推断为首次覆盖，按“未标准化”计
        "rating_change": "unknown",
        "target_price": target,
        "current_price": price,
        "upside_pct": upside,
        "eps_forecast": {"y1": eps, "y2": None, "y3": None},
        "eps_period": str(rec.get("quarter") or "").strip() or None,
        "pages": None,
        "source": "tushare",
        "score": None,
        "grade": None,
        "factors": {},
        "reasons": [],
        "pdf_url": "",
    }


# ---------------------------------------------------------------------------
# 评分
# ---------------------------------------------------------------------------

def _score_stock_items(items: list[dict]) -> list[dict]:
    today = now_tz().date()
    for it in items:
        factors = {"target": 0, "rating": 0, "forecast": 0, "depth": 0,
                   "scarcity": 0, "timeliness": 0}
        reasons: list[str] = []

        upside = it.get("upside_pct")
        if upside is not None:
            if upside >= 30:
                factors["target"] = 25
            elif upside >= 20:
                factors["target"] = 20
            elif upside >= 10:
                factors["target"] = 14
            elif upside >= 0:
                factors["target"] = 8
            if upside > 0:
                reasons.append(f"目标价上行 {upside:.0f}%")

        rc = it.get("rating_change")
        if rc == "first":
            factors["rating"] = 20
            reasons.append("首次覆盖")
        elif rc == "upgrade":
            factors["rating"] = 16
            reasons.append("评级上调")
        elif rc == "maintain":
            factors["rating"] = 8
        elif rc == "downgrade":
            factors["rating"] = 0
        else:
            factors["rating"] = 6

        pct = it.pop("eps_change_pct", None)
        if pct is not None:
            if pct >= 10:
                factors["forecast"] = 20
                reasons.append(f"盈利预测上调 {pct:.0f}%")
            elif pct >= 5:
                factors["forecast"] = 15
                reasons.append(f"盈利预测上调 {pct:.0f}%")
            elif pct >= 0:
                factors["forecast"] = 10

        # 篇幅优先：≥20 页即视为深度报告，标题「深度」只作小加成
        pages = it.get("pages")
        if pages:
            if pages >= 20:
                factors["depth"] += 12
            elif pages >= 10:
                factors["depth"] += 6
            elif pages >= 5:
                factors["depth"] += 3
        if "深度" in it.get("title", ""):
            factors["depth"] += 4
            reasons.append("深度报告")
        factors["depth"] = min(factors["depth"], 15)
        if pages and pages >= 20:
            reasons.append(f"篇幅 {pages} 页")

        coverage = it.pop("_coverage", None)
        if coverage is None:
            # 东财无 90 日历史（多为 Tushare 补入），数据不足取中性分，不误报「覆盖稀缺」
            factors["scarcity"] = 6
        elif coverage < 3:
            factors["scarcity"] = 10
            reasons.append("覆盖稀缺")
        elif coverage <= 10:
            factors["scarcity"] = 6
        else:
            factors["scarcity"] = 2

        days = _days_since(it.get("publish_date"), today)
        if days is not None:
            if days <= 1:
                factors["timeliness"] = 10
                reasons.append("近 1 日发布")
            elif days <= 3:
                factors["timeliness"] = 7
            elif days <= 7:
                factors["timeliness"] = 3

        if len(reasons) < 2:
            if it.get("org"):
                reasons.append(f"{it['org']}覆盖")
            if pages:
                reasons.append(f"{pages} 页")

        it["factors"] = factors
        it["score"] = sum(factors.values())
        it["grade"] = _grade(it["score"])
        it["reasons"] = reasons[:4]
    return items


def _score_industry_items(items: list[dict], heat_pct: dict[str, float]) -> list[dict]:
    today = now_tz().date()
    for it in items:
        factors = {"heat": 0, "rating": 0, "tier": 0, "depth": 0, "timeliness": 0}
        reasons: list[str] = []

        hp = heat_pct.get(it.get("industry") or "", 0.0)
        factors["heat"] = round(hp * 25)
        if hp >= 0.8:
            reasons.append("行业热度居前")
        elif hp >= 0.5:
            reasons.append("行业关注度较高")

        rc = it.get("rating_change")
        if rc == "first":
            factors["rating"] = 20
            reasons.append("首次覆盖")
        elif rc == "upgrade":
            factors["rating"] = 16
            reasons.append("评级上调")
        elif rc == "maintain":
            factors["rating"] = 6
        elif rc == "downgrade":
            factors["rating"] = 0
        else:
            factors["rating"] = 4

        # 机构层级收紧，避免行业榜 A 泛滥
        if it.get("org") in _TOP_BROKERS:
            factors["tier"] = 15
            reasons.append("头部券商")
        else:
            factors["tier"] = 8

        pages = it.get("pages")
        if pages:
            if pages >= 20:
                factors["depth"] += 12
            elif pages >= 10:
                factors["depth"] += 6
            elif pages >= 5:
                factors["depth"] += 3
        if "深度" in it.get("title", ""):
            factors["depth"] += 4
            reasons.append("深度报告")
        factors["depth"] = min(factors["depth"], 20)
        if pages and pages >= 20:
            reasons.append(f"篇幅 {pages} 页")

        days = _days_since(it.get("publish_date"), today)
        if days is not None:
            if days <= 1:
                factors["timeliness"] = 15
                reasons.append("近 1 日发布")
            elif days <= 3:
                factors["timeliness"] = 10
            elif days <= 7:
                factors["timeliness"] = 5

        if len(reasons) < 2:
            if it.get("org"):
                reasons.append(f"{it['org']}覆盖")
            if pages:
                reasons.append(f"{pages} 页")

        it["factors"] = factors
        it["score"] = sum(factors.values())
        it["grade"] = _grade(it["score"])
        it["reasons"] = reasons[:4]
    return items


# ---------------------------------------------------------------------------
# Tushare 指标快照（只读库）
# ---------------------------------------------------------------------------

async def _load_snapshot_index() -> tuple[dict, str]:
    """读取近 40 天 Tushare 快照，返回 {(code6, date, org): record}。"""
    try:
        from app.core.database import get_mongo_db

        db = get_mongo_db()
        since = (now_tz().date() - timedelta(days=40)).strftime("%Y-%m-%d")
        cursor = db[METRICS_COLLECTION].find({"report_date": {"$gte": since}})
        rows = await cursor.to_list(length=20000)
    except Exception as e:
        logger.warning(f"研报指标快照读取失败: {type(e).__name__}: {e}")
        return {}, "unavailable"

    index: dict[tuple, dict] = {}
    for r in rows:
        code = str(r.get("ts_code") or "").split(".")[0]
        d = _norm_date(r.get("report_date"))
        org = _norm_org(r.get("org_name"))
        if not code or not d or not org:
            continue
        rec = {k: _py(v) for k, v in r.items() if k != "_id"}
        key = (code, d, org)
        existing = index.get(key)
        # 同一研报可能有多行（不同季度），优先保留带目标价的那行
        if existing is None or (_rec_target(rec) is not None and _rec_target(existing) is None):
            index[key] = rec

    status = "unavailable"
    if rows:
        latest = max((d for (_c, d, _o) in index), default=None)
        if latest:
            try:
                lag = (now_tz().date() - datetime.strptime(latest, "%Y-%m-%d").date()).days
                status = "stale" if lag > 2 else "ok"
            except ValueError:
                status = "ok"
    return index, status


def snapshot_tushare_reports(date_str: str = "", start_date: str = "",
                             end_date: str = "") -> dict:
    """拉取并落库 Tushare report_rc 全市场快照（同步函数，仅每日任务/启动补种调用）。

    Tushare 硬约束 1 次/分钟，因此只允许在本函数中调用，且每天一次。
    支持按日期区间一次拉多天（start_date/end_date），让每日一次调用即可覆盖近一周窗口。
    """
    try:
        from app.services.basics_sync.utils import get_pro
    except Exception as e:
        return {"ok": False, "reason": f"tushare 依赖不可用: {e}"}
    try:
        pro = get_pro()
    except Exception as e:
        return {"ok": False, "reason": f"tushare 初始化失败: {e}"}
    if pro is None:
        return {"ok": False, "reason": "缺少 TUSHARE_TOKEN"}

    if not (start_date and end_date) and not date_str:
        date_str = now_tz().strftime("%Y%m%d")

    df = None
    last_err = ""
    if start_date and end_date:
        try:
            df = pro.report_rc(start_date=start_date, end_date=end_date)
        except Exception as e:  # 限频/网络等
            last_err = f"{type(e).__name__}: {e}"
            logger.warning(f"Tushare report_rc 区间调用失败（{start_date}~{end_date}）: {last_err}")
    else:
        for kw in ("report_date", "trade_date"):
            try:
                df = pro.report_rc(**{kw: date_str})
                break
            except TypeError:
                continue
            except Exception as e:  # 限频/网络等
                last_err = f"{type(e).__name__}: {e}"
                logger.warning(f"Tushare report_rc 调用失败（{kw}={date_str}）: {last_err}")
                continue
    if df is None:
        return {"ok": False, "reason": last_err or "调用失败"}
    try:
        if getattr(df, "empty", True):
            return {"ok": True, "count": 0, "date": f"{start_date}~{end_date}" if start_date else date_str}
    except Exception:
        pass

    try:
        from pymongo import UpdateOne

        from app.core.database import get_mongo_db_sync

        db = get_mongo_db_sync()
        col = db[METRICS_COLLECTION]
        ops = []
        synced_at = now_tz().isoformat()
        for rec in df.to_dict("records"):
            doc = {k: _py(v) for k, v in rec.items()}
            doc["report_date"] = _norm_date(doc.get("report_date") or date_str)
            doc["synced_at"] = synced_at
            key = {
                "ts_code": doc.get("ts_code"),
                "report_date": doc["report_date"],
                "org_name": doc.get("org_name"),
                "report_title": doc.get("report_title"),
            }
            ops.append(UpdateOne(key, {"$set": doc}, upsert=True))
        if ops:
            col.bulk_write(ops, ordered=False)
        span = f"{start_date}~{end_date}" if start_date else date_str
        return {"ok": True, "count": len(ops), "date": span}
    except Exception as e:
        logger.error(f"研报快照落库失败: {type(e).__name__}: {e}", exc_info=True)
        return {"ok": False, "reason": f"落库失败: {e}"}


# ---------------------------------------------------------------------------
# 构建各范围榜单
# ---------------------------------------------------------------------------

async def _build_scope(scope: str) -> dict:
    today = now_tz().date()
    qtype = SCOPE_QTYPE.get(scope, 0)
    rows = await asyncio.to_thread(
        _fetch_reports, qtype, SCOPE_HISTORY_DAYS.get(scope, 7), SCOPE_MAX_PAGES.get(scope, 8)
    )
    metrics_index, snapshot_status = await _load_snapshot_index()

    if scope == "stock":
        valid = _valid_stock_rows(rows)
        coverage = Counter(str(r.get("stockCode") or "") for r in valid)
        eps_change = _eps_change_map(valid)
        display_rows = _dedupe(valid)

        # 个股 → 行业映射（用东财 90 日数据补全 Tushare 条目的行业）
        industry_map: dict[str, str] = {}
        for r in valid:
            code = str(r.get("stockCode") or "")
            ind = _industry_of(r)
            if code and ind and code not in industry_map:
                industry_map[code] = ind

        em_keys = {
            (str(r.get("stockCode") or ""), _norm_date(r.get("publishDate")),
             _norm_org(r.get("orgSName") or r.get("orgName")))
            for r in display_rows
        }

        prepared: list[tuple[dict, float | None]] = []
        target_codes: set[str] = set()
        for r in display_rows:
            target = _target_price_from_em(r)
            if target is None:
                target = _tushare_target(r, metrics_index)
            prepared.append((r, target))
            if target is not None:
                target_codes.add(str(r.get("stockCode") or ""))

        # Tushare 补充发现源：带目标价、且东财同日同机构未覆盖的研报
        synth: list[tuple[dict, str, str, float]] = []
        for (code, d, org_n), rec in metrics_index.items():
            if (code, d, org_n) in em_keys:
                continue
            target = _rec_target(rec)
            if target is None or not str(rec.get("report_title") or "").strip():
                continue
            synth.append((rec, code, d or "", target))
            target_codes.add(code)

        prices = await asyncio.to_thread(_fetch_prices, target_codes) if target_codes else {}

        items: list[dict] = []
        for r, target in prepared:
            code = str(r.get("stockCode") or "")
            item = _make_item(r, target, prices.get(code))
            item["eps_change_pct"] = eps_change.get(_row_key(r))
            item["_coverage"] = coverage.get(code, 0)
            items.append(item)
        for rec, code, d, target in synth:
            item = _make_tushare_item(rec, code, d, target, prices.get(code))
            item["industry"] = industry_map.get(code, "")
            item["eps_change_pct"] = None
            # 东财无历史时无法判断覆盖度，置 None 让评分取中性，避免虚高
            item["_coverage"] = coverage.get(code)
            items.append(item)
        items = _score_stock_items(items)

    elif scope == "industry":
        valid = _valid_industry_rows(rows)
        counts5: Counter = Counter()
        for r in valid:
            days = _days_since(_norm_date(r.get("publishDate")), today)
            if days is not None and days <= 4:
                ind = _industry_of(r)
                if ind:
                    counts5[ind] += 1
        names = list(counts5)
        heat_pct: dict[str, float] = {}
        if len(names) <= 1:
            for n in names:
                heat_pct[n] = 1.0
        else:
            ordered = sorted(names, key=lambda n: counts5[n])
            for idx, n in enumerate(ordered):
                heat_pct[n] = idx / (len(ordered) - 1)

        items = [_make_item(r, None, None) for r in valid]
        items = _score_industry_items(items, heat_pct)

    else:  # macro：不评分，剔除晨会/晨报等每日噪声后按时间倒序
        items = []
        for r in rows:
            title = str(r.get("title") or "").strip()
            if not title or any(k in title for k in _MACRO_NOISE):
                continue
            item = _make_item(r, None, None)
            item["score"] = None
            item["grade"] = None
            item["reasons"] = []
            items.append(item)
        items.sort(key=lambda x: x.get("publish_date") or "", reverse=True)

    # 缓存瘦身：只保留最近 10 天明细（页面窗口最大 7 天），覆盖数/预测变化已在上面算好
    cutoff = today - timedelta(days=10)
    items = [it for it in items if (_parse_date(it.get("publish_date")) or today) >= cutoff]

    return {
        "generated_at": now_tz().isoformat(),
        "scope": scope,
        "source_status": {"eastmoney": "ok", "tushare": snapshot_status},
        "items": items,
    }


# ---------------------------------------------------------------------------
# 读取与过滤
# ---------------------------------------------------------------------------

def _match_tag(item: dict, tag: str) -> bool:
    if tag == "target":
        return bool(item.get("target_price"))
    if tag == "first":
        return item.get("rating_change") == "first"
    if tag == "upgrade":
        return item.get("rating_change") == "upgrade"
    if tag == "deep":
        return ("深度" in (item.get("title") or "")) or ((item.get("pages") or 0) >= 10)
    return True


def _respond(build: dict, scope: str, window: int, industry: str, tag: str,
             limit: int, cached_flag: bool, degraded: bool = False) -> dict:
    today = now_tz().date()
    window_days = max(1, min(int(window or 3), 7))
    cutoff = today - timedelta(days=window_days - 1)

    all_items = build.get("items") or []
    window_items = [it for it in all_items
                    if (_parse_date(it.get("publish_date")) or today) >= cutoff]
    valid_total = len(window_items)

    if scope == "macro":
        listed_items = window_items
    else:
        listed_items = [i for i in window_items if i.get("grade")]

    value_listed = [i for i in listed_items if i.get("grade") in ("S", "A", "B")]
    observation = sum(1 for i in listed_items if i.get("grade") == "C")
    grade_counts = Counter(i.get("grade") for i in listed_items if i.get("grade"))

    with_target = sum(1 for i in window_items if i.get("target_price"))
    first_count = sum(1 for i in window_items if i.get("rating_change") == "first")
    ind_counts = Counter(i.get("industry") for i in window_items if i.get("industry"))
    hot_industry = ind_counts.most_common(1)[0][0] if ind_counts else "—"

    facets = {
        "industries": [{"name": n, "count": c} for n, c in ind_counts.most_common()]
        if scope != "macro" else []
    }

    items = list(listed_items)
    if scope != "macro":
        if industry:
            items = [i for i in items if i.get("industry") == industry]
        if tag and tag != "all":
            items = [i for i in items if _match_tag(i, tag)]
        items.sort(key=lambda x: (x.get("score") or 0, x.get("publish_date") or ""), reverse=True)
    else:
        items.sort(key=lambda x: x.get("publish_date") or "", reverse=True)

    items = items[:max(1, min(int(limit or 30), 500))]

    return {
        "generated_at": build.get("generated_at") or now_tz().isoformat(),
        "cached": cached_flag,
        "degraded": degraded,
        "window_days": window_days,
        "source_status": build.get("source_status") or {"eastmoney": "failed", "tushare": "unavailable"},
        "kpis": {
            "total": valid_total,
            "listed": len(value_listed) if scope != "macro" else valid_total,
            "observation": observation,
            "with_target": with_target,
            "first_coverage": first_count,
            "hot_industry": hot_industry,
            "grades": {
                "S": grade_counts.get("S", 0),
                "A": grade_counts.get("A", 0),
                "B": grade_counts.get("B", 0),
                "C": grade_counts.get("C", 0),
            },
        },
        "facets": facets,
        "items": items,
    }


def empty_response(scope: str = "stock", window: int = 3) -> dict:
    return {
        "generated_at": now_tz().isoformat(),
        "cached": False,
        "degraded": True,
        "window_days": max(1, min(int(window or 3), 30)),
        "source_status": {"eastmoney": "failed", "tushare": "unavailable"},
        "kpis": {"total": 0, "listed": 0, "observation": 0, "with_target": 0,
                 "first_coverage": 0, "hot_industry": "—",
                 "grades": {"S": 0, "A": 0, "B": 0, "C": 0}},
        "facets": {"industries": []},
        "items": [],
    }


def _radar_ttl() -> int:
    """盘后（20:00~次日 08:30）2 小时，否则 30 分钟。"""
    now = now_tz()
    minutes = now.hour * 60 + now.minute
    if minutes >= 20 * 60 or minutes < 8 * 60 + 30:
        return 7200
    return 1800


async def _build_and_store(scope: str) -> dict:
    key = _CACHE_KEY.format(scope=scope)
    build = await _build_scope(scope)
    ttl = _radar_ttl()
    await set_cache(key, build, ttl=ttl)
    await set_cache(f"{key}:stale", build, ttl=86400)
    return build


async def get_research_radar(scope: str = "stock", window: int = 3, industry: str = "",
                             tag: str = "all", limit: int = 30) -> dict:
    scope = scope if scope in SCOPE_QTYPE else "stock"
    key = _CACHE_KEY.format(scope=scope)
    hit = await get_cache(key)

    async def _builder():
        return await _build_scope(scope)

    try:
        build = await cached(
            key,
            _builder,
            ttl=_radar_ttl(),
            swr=True,
            stale_ttl=86400,
            valid=lambda d: (d or {}).get("source_status", {}).get("eastmoney") == "ok",
        )
        return _respond(build, scope, window, industry, tag, limit, cached_flag=hit is not None)
    except Exception as e:
        logger.error(f"研报雷达构建失败 scope={scope}: {type(e).__name__}: {e}", exc_info=True)
        stale = await get_cache(f"{key}:stale")
        if stale:
            return _respond(stale, scope, window, industry, tag, limit,
                            cached_flag=True, degraded=True)
        return empty_response(scope, window)


async def refresh_research_radar(scope: str = "stock") -> dict:
    """强制重建（5 分钟防抖）：范围内重复请求直接返回上次结果。"""
    scope = scope if scope in SCOPE_QTYPE else "stock"
    now = time.time()
    if now - _refresh_at.get(scope, 0) < 300:
        build = await get_cache(_CACHE_KEY.format(scope=scope))
        if build:
            return _respond(build, scope, 3, "", "all", 30, cached_flag=True)
    build = await _build_and_store(scope)
    _refresh_at[scope] = time.time()
    return _respond(build, scope, 3, "", "all", 30, cached_flag=False)


# ---------------------------------------------------------------------------
# 详情
# ---------------------------------------------------------------------------

def _fetch_consensus(code: str) -> list[dict]:
    """同花顺一致预期（机构数/最小/均值/最大），仅详情抽屉按需调用。"""
    try:
        ak = astock._akshare()
        df = ak.stock_profit_forecast_ths(symbol=code)
        if df is None or df.empty:
            return []
        return [{k: _py(v) for k, v in rec.items()} for rec in df.to_dict("records")]
    except Exception as e:
        logger.warning(f"一致预期获取失败 {code}: {type(e).__name__}: {e}")
        return []


async def get_report_detail(info_code: str = "", code: str = "", report_date: str = "",
                            org: str = "") -> dict:
    # 优先从缓存榜单中定位该研报，补全东财字段
    item = None
    for scope in SCOPE_QTYPE:
        build = await get_cache(_CACHE_KEY.format(scope=scope))
        if not build:
            continue
        for it in build.get("items") or []:
            if info_code and it.get("info_code") == info_code:
                item = it
                break
        if item:
            break

    code6 = str(code or (item or {}).get("stock_code") or "").split(".")[0]
    d = _norm_date(report_date or (item or {}).get("publish_date"))
    org_n = _norm_org(org or (item or {}).get("org"))

    metrics_index, snapshot_status = await _load_snapshot_index()
    tushare = metrics_index.get((code6, d, org_n)) if (code6 and d and org_n) else None
    tushare_list = [
        v for (c, dd, _o), v in metrics_index.items() if c == code6 and dd == d
    ] if (code6 and d) else []

    consensus = await asyncio.to_thread(_fetch_consensus, code6) if code6 else []

    return {
        "info_code": info_code,
        "item": item,
        "tushare": tushare,
        "tushare_list": tushare_list[:5],
        "consensus": consensus,
        "source_status": {"tushare": snapshot_status},
    }
