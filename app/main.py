"""
TradingAgents-CN v1.0.0-preview FastAPI Backend
主应用程序入口

Copyright (c) 2025 hsliuping. All rights reserved.
版权所有 (c) 2025 hsliuping。保留所有权利。

This software is proprietary and confidential. Unauthorized copying, distribution,
or use of this software, via any medium, is strictly prohibited.
本软件为专有和机密软件。严禁通过任何媒介未经授权复制、分发或使用本软件。

For commercial licensing, please contact: hsliup@163.com
商业许可咨询，请联系：hsliup@163.com
"""

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.database import close_db, init_db
from app.core.logging_config import setup_logging

# 港股和美股改为按需获取+缓存模式，不再需要定时同步任务
# from app.worker.hk_sync_service import ...
# from app.worker.us_sync_service import ...
from app.middleware.operation_log_middleware import OperationLogMiddleware
from app.routers import (
    akshare_init,
    analysis,
    baostock_init,
    cache,
    config,
    data_status,
    database,
    favorites,
    financial_data,
    health,
    historical_data,
    internal_messages,
    logs,
    model_capabilities,
    multi_period_sync,
    multi_source_sync,
    news_data,
    operation_logs,
    portfolio,
    queue,
    reports,
    retail,
    screening,
    social_media,
    sse,
    tags,
    tushare_init,
    usage_statistics,
)
from app.routers import auth_db as auth
from app.routers import multi_market_stocks as multi_market_stocks_router
from app.routers import notifications as notifications_router
from app.routers import paper as paper_router
from app.routers import scheduler as scheduler_router
from app.routers import stock_data as stock_data_router
from app.routers import stock_sync as stock_sync_router
from app.routers import stocks as stocks_router
from app.routers import sync as sync_router
from app.routers import vibe_research as vibe_router
from app.routers import websocket_notifications as websocket_notifications_router
from app.services.multi_source_basics_sync_service import MultiSourceBasicsSyncService
from app.services.quotes_ingestion_service import QuotesIngestionService
from app.services.scheduler_service import set_scheduler_instance
from app.utils.scheduler_utils import cron_trigger
from app.utils.timezone import get_tz, now_tz, to_config_tz
from app.worker.akshare_sync_service import (
    run_akshare_basic_info_sync,
    run_akshare_financial_sync,
    run_akshare_historical_sync,
    run_akshare_quotes_sync,
    run_akshare_status_check,
)
from app.worker.baostock_sync_service import (
    run_baostock_basic_info_sync,
    run_baostock_daily_quotes_sync,
    run_baostock_historical_sync,
    run_baostock_status_check,
)
from app.worker.tushare_sync_service import (
    run_tushare_daily_basic_sync,
    run_tushare_daily_moneyflow_sync,
    run_tushare_historical_sync,
    run_tushare_status_check,
)

# --- 新闻数据同步"有界化"硬时限（秒）：弱网下任何一步都不无限等待 ---
# 单股 ≤60s、市场新闻 ≤300s，任务总时长 = 自选股数×60s + 300s，天然有界，
# 不再出现单次同步拖数小时占用调度资源、拖累其它 cron 的情况。
NEWS_STOCK_FETCH_TIMEOUT = 60
NEWS_MARKET_FETCH_TIMEOUT = 300


def get_version() -> str:
    """从 VERSION 文件读取版本号"""
    try:
        version_file = Path(__file__).parent.parent / "VERSION"
        if version_file.exists():
            return version_file.read_text(encoding='utf-8').strip()
    except Exception:
        pass
    return "1.0.0"  # 默认版本号


async def _print_config_summary(logger):
    """显示配置摘要"""
    try:
        logger.info("=" * 70)
        logger.info("📋 TradingAgents-CN Configuration Summary")
        logger.info("=" * 70)

        # .env 文件路径信息
        import os
        from pathlib import Path
        
        current_dir = Path.cwd()
        logger.info(f"📁 Current working directory: {current_dir}")
        
        # 检查可能的 .env 文件位置
        env_files_to_check = [
            current_dir / ".env",
            current_dir / "app" / ".env",
            Path(__file__).parent.parent / ".env",  # 项目根目录
        ]
        
        logger.info("🔍 Checking .env file locations:")
        env_file_found = False
        for env_file in env_files_to_check:
            if env_file.exists():
                logger.info(f"  ✅ Found: {env_file} (size: {env_file.stat().st_size} bytes)")
                env_file_found = True
                # 显示文件的前几行（隐藏敏感信息）
                try:
                    with open(env_file, encoding='utf-8') as f:
                        lines = f.readlines()[:5]  # 只读前5行
                        logger.info("     Preview (first 5 lines):")
                        for i, line in enumerate(lines, 1):
                            # 隐藏包含密码、密钥等敏感信息的行
                            if any(keyword in line.upper() for keyword in ['PASSWORD', 'SECRET', 'KEY', 'TOKEN']):
                                logger.info(f"       {i}: {line.split('=')[0]}=***")
                            else:
                                logger.info(f"       {i}: {line.strip()}")
                except Exception as e:
                    logger.warning(f"     Could not preview file: {e}")
            else:
                logger.info(f"  ❌ Not found: {env_file}")
        
        if not env_file_found:
            logger.warning("⚠️  No .env file found in checked locations")
        
        # Pydantic Settings 配置加载状态
        logger.info("⚙️  Pydantic Settings Configuration:")
        logger.info(f"  • Settings class: {settings.__class__.__name__}")
        logger.info(f"  • Config source: {getattr(settings.model_config, 'env_file', 'Not specified')}")
        logger.info(f"  • Encoding: {getattr(settings.model_config, 'env_file_encoding', 'Not specified')}")
        
        # 显示一些关键配置值的来源（环境变量 vs 默认值）
        key_settings = ['HOST', 'PORT', 'DEBUG', 'MONGODB_HOST', 'REDIS_HOST']
        logger.info("  • Key settings sources:")
        for setting_name in key_settings:
            env_var_name = setting_name
            env_value = os.getenv(env_var_name)
            config_value = getattr(settings, setting_name, None)
            if env_value is not None:
                logger.info(f"    - {setting_name}: from environment variable ({config_value})")
            else:
                logger.info(f"    - {setting_name}: using default value ({config_value})")
        
        # 环境信息
        env = "Production" if settings.is_production else "Development"
        logger.info(f"Environment: {env}")

        # 数据库连接
        logger.info(f"MongoDB: {settings.MONGODB_HOST}:{settings.MONGODB_PORT}/{settings.MONGODB_DATABASE}")
        logger.info(f"Redis: {settings.REDIS_HOST}:{settings.REDIS_PORT}/{settings.REDIS_DB}")

        # 代理配置
        import os
        if settings.HTTP_PROXY or settings.HTTPS_PROXY:
            logger.info("Proxy Configuration:")
            if settings.HTTP_PROXY:
                logger.info(f"  HTTP_PROXY: {settings.HTTP_PROXY}")
            if settings.HTTPS_PROXY:
                logger.info(f"  HTTPS_PROXY: {settings.HTTPS_PROXY}")
            if settings.NO_PROXY:
                # 只显示前3个域名
                no_proxy_list = settings.NO_PROXY.split(',')
                if len(no_proxy_list) <= 3:
                    logger.info(f"  NO_PROXY: {settings.NO_PROXY}")
                else:
                    logger.info(f"  NO_PROXY: {','.join(no_proxy_list[:3])}... ({len(no_proxy_list)} domains)")
            logger.info("  ✅ Proxy environment variables set successfully")
        else:
            logger.info("Proxy: Not configured (direct connection)")

        # 检查大模型配置
        try:
            from app.services.config_service import config_service
            config = await config_service.get_system_config()
            if config and config.llm_configs:
                enabled_llms = [llm for llm in config.llm_configs if llm.enabled]
                logger.info(f"Enabled LLMs: {len(enabled_llms)}")
                if enabled_llms:
                    for llm in enabled_llms[:3]:  # 只显示前3个
                        logger.info(f"  • {llm.provider}: {llm.model_name}")
                    if len(enabled_llms) > 3:
                        logger.info(f"  • ... and {len(enabled_llms) - 3} more")
                else:
                    logger.warning("⚠️  No LLM enabled. Please configure at least one LLM in Web UI.")
            else:
                logger.warning("⚠️  No LLM configured. Please configure at least one LLM in Web UI.")
        except Exception as e:
            logger.warning(f"⚠️  Failed to check LLM configs: {e}")

        # 检查数据源配置
        try:
            if config and config.data_source_configs:
                enabled_sources = [ds for ds in config.data_source_configs if ds.enabled]
                logger.info(f"Enabled Data Sources: {len(enabled_sources)}")
                if enabled_sources:
                    for ds in enabled_sources[:3]:  # 只显示前3个
                        logger.info(f"  • {ds.type.value}: {ds.name}")
                    if len(enabled_sources) > 3:
                        logger.info(f"  • ... and {len(enabled_sources) - 3} more")
            else:
                logger.info("Data Sources: Using default (AKShare)")
        except Exception as e:
            logger.warning(f"⚠️  Failed to check data source configs: {e}")

        logger.info("=" * 70)
    except Exception as e:
        logger.error(f"Failed to print config summary: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时初始化
    setup_logging()
    logger = logging.getLogger("app.main")

    # 验证启动配置
    try:
        from app.core.startup_validator import validate_startup_config
        validate_startup_config()
    except Exception as e:
        logger.error(f"配置验证失败: {e}")
        raise

    await init_db()

    # 清理僵尸回测任务：后端进程被重启/崩溃时，守护线程被杀，
    # Redis 中会残留"running"但永无进度的任务，前端据此外推出离谱 ETA。
    # 启动时自动将这些长时间无更新的任务标记为 failure，避免误导用户。
    try:
        from app.strategy_system.task_manager import cleanup_stale_tasks
        _cleaned = cleanup_stale_tasks()
        if _cleaned:
            logger.info(f"🧹 启动时清理 {_cleaned} 个僵尸回测任务（标记为失败）")
    except Exception as _e:
        logger.warning(f"⚠️ 僵尸回测任务清理失败（不影响主流程）: {_e}")

    #  配置桥接：将统一配置写入环境变量，供 TradingAgents 核心库使用
    try:
        from app.core.config_bridge import bridge_config_to_env
        bridge_config_to_env()
    except Exception as e:
        logger.warning(f"⚠️  配置桥接失败: {e}")
        logger.warning("⚠️  TradingAgents 将使用 .env 文件中的配置")

    # Apply dynamic settings (log_level, enable_monitoring) from ConfigProvider
    try:
        from app.services.config_provider import (
            provider as config_provider,  # local import to avoid early DB init issues
        )
        eff = await config_provider.get_effective_system_settings()
        desired_level = str(eff.get("log_level", "INFO")).upper()
        setup_logging(log_level=desired_level)
        for name in ("webapi", "worker", "uvicorn", "fastapi"):
            logging.getLogger(name).setLevel(desired_level)
        try:
            from app.middleware.operation_log_middleware import set_operation_log_enabled
            set_operation_log_enabled(bool(eff.get("enable_monitoring", True)))
        except Exception:
            pass
    except Exception as e:
        logging.getLogger("webapi").warning(f"Failed to apply dynamic settings: {e}")

    # 显示配置摘要
    await _print_config_summary(logger)

    logger.info("TradingAgents FastAPI backend started")

    # 启动期：若需要在休市时补充上一交易日收盘快照
    if settings.QUOTES_BACKFILL_ON_STARTUP:
        try:
            qi = QuotesIngestionService()
            await qi.ensure_indexes()
            await qi.backfill_last_close_snapshot_if_needed()
            # 启动期：校验 market_quotes 数据一致性，自动修复单位异常（bug-012 遗留防护）
            await qi.verify_and_repair_market_quotes()
        except Exception as e:
            logger.warning(f"Startup backfill failed (ignored): {e}")

    # 启动每日定时任务：可配置
    scheduler: AsyncIOScheduler | None = None
    try:
        scheduler = AsyncIOScheduler(
            timezone=get_tz(),
            job_defaults={
                'misfire_grace_time': 300,  # 5分钟容错，避免任务堆积时被丢弃
                'coalesce': True,           # 合并堆积的触发，只执行一次
            }
        )

        # 使用多数据源同步服务（支持自动切换）
        multi_source_service = MultiSourceBasicsSyncService()

        # 根据 TUSHARE_ENABLED 配置决定优先数据源
        # 如果 Tushare 被禁用，系统会自动使用其他可用数据源（AKShare/BaoStock）
        preferred_sources = None  # None 表示使用默认优先级顺序

        if settings.TUSHARE_ENABLED:
            # Tushare 启用时，优先使用 Tushare
            preferred_sources = ["tushare", "akshare", "baostock"]
            logger.info("📊 股票基础信息同步优先数据源: Tushare > AKShare > BaoStock")
        else:
            # Tushare 禁用时，使用 AKShare 和 BaoStock
            preferred_sources = ["akshare", "baostock"]
            logger.info("📊 股票基础信息同步优先数据源: AKShare > BaoStock (Tushare已禁用)")

        # 立即在启动后尝试一次（不阻塞）：延迟执行，避免与启动期初始化争抢资源
        async def run_sync_with_sources():
            await asyncio.sleep(15)
            await multi_source_service.run_full_sync(force=False, preferred_sources=preferred_sources)

        asyncio.create_task(run_sync_with_sources())

        # 🔥 bug-fix：APScheduler 不 await 普通 lambda 返回的协程（函数体从不执行，却记录 success）。
        # 必须用 async 函数注册，调度才会真正运行 run_full_sync。
        async def _run_basics_sync():
            await multi_source_service.run_full_sync(force=False, preferred_sources=preferred_sources)
            # 数据源状态检查已合并至此（原独立 tushare_status_check 每日8:30 已删除）：
            # 基础信息同步本身就是多数据源健康探测，尾部串行做一次状态检查即可，
            # 减少一个独立调度条目（任务总数 18→17）。
            if settings.TUSHARE_UNIFIED_ENABLED and settings.TUSHARE_STATUS_CHECK_ENABLED:
                try:
                    await run_tushare_status_check()
                except Exception as e:
                    logger.warning(f"⚠️ 基础同步尾部状态检查失败（不影响基础同步结果）: {e}")

        # 配置调度：优先使用 CRON，其次使用 HH:MM
        if settings.SYNC_STOCK_BASICS_ENABLED:
            if settings.SYNC_STOCK_BASICS_CRON:
                # 如果提供了cron表达式
                scheduler.add_job(
                    _run_basics_sync,
                    cron_trigger(settings.SYNC_STOCK_BASICS_CRON, timezone=get_tz()),
                    id="basics_sync_service",
                    name="股票基础信息同步（多数据源）"
                )
                logger.info(f"📅 Stock basics sync scheduled by CRON: {settings.SYNC_STOCK_BASICS_CRON} ({settings.TIMEZONE})")
            else:
                hh, mm = (settings.SYNC_STOCK_BASICS_TIME or "06:30").split(":")
                scheduler.add_job(
                    _run_basics_sync,
                    CronTrigger(hour=int(hh), minute=int(mm), timezone=get_tz()),
                    id="basics_sync_service",
                    name="股票基础信息同步（多数据源）"
                )
                logger.info(f"📅 Stock basics sync scheduled daily at {settings.SYNC_STOCK_BASICS_TIME} ({settings.TIMEZONE})")

        # 实时行情入库任务（每N秒），内部自判交易时段
        if settings.QUOTES_INGEST_ENABLED:
            quotes_ingestion = QuotesIngestionService()
            # P4-10：启动期 DB 初始化失败不阻塞启动，降级为记严重日志（后续调度仍注册）
            try:
                await quotes_ingestion.ensure_indexes()
            except Exception as e:
                logger.critical(f"⛔ 启动期 quotes_ingestion 索引初始化失败（降级跳过，行情入库可能异常）: {e}")

            # 付费 Tushare 用户自动切换到高频采集，免费用户使用配置值
            ingest_interval = settings.QUOTES_INGEST_INTERVAL_SECONDS
            if settings.QUOTES_AUTO_DETECT_TUSHARE_PERMISSION:
                try:
                    is_premium = quotes_ingestion._check_tushare_permission()
                    if is_premium:
                        # premium/vip 用户：有 rt_k 权限，使用 30 秒高频采集
                        ingest_interval = min(settings.QUOTES_INGEST_INTERVAL_SECONDS, 30)
                        logger.info(f"✅ 检测到 Tushare rt_k 权限（premium/vip），实时行情采集间隔调整为 {ingest_interval}s")
                    elif settings.TUSHARE_ENABLED and settings.TUSHARE_TIER.lower() not in ("free", ""):
                        # standard/basic 付费用户：无 rt_k 权限，但走 AKShare 可用更短间隔（120秒）
                        # 120s 为降频后的折中：60s→120s 减半全市场采集 I/O，K线/预警延迟最多2分钟
                        ingest_interval = min(settings.QUOTES_INGEST_INTERVAL_SECONDS, 120)
                        logger.info(f"✅ Tushare {settings.TUSHARE_TIER} 付费用户（无 rt_k），走 AKShare 采集间隔调整为 {ingest_interval}s")
                    else:
                        logger.info(f"ℹ️ Tushare 免费用户，保持配置的采集间隔 {ingest_interval}s")
                except Exception as e:
                    logger.warning(f"Tushare 权限检测失败，使用配置间隔 {ingest_interval}s: {e}")

            scheduler.add_job(
                quotes_ingestion.run_once,  # coroutine function; AsyncIOScheduler will await it
                IntervalTrigger(seconds=ingest_interval, timezone=get_tz()),
                id="quotes_ingestion_service",
                name="实时行情入库服务"
            )
            logger.info(f"⏱ 实时行情入库任务已启动: 每 {ingest_interval}s")

        # 监控中心规则评估任务（每 N 秒，基于已入库行情）
        if settings.MONITOR_ENABLED:
            from app.services.monitor_service import monitor_service
            # P4-10：启动期 DB 初始化失败不阻塞启动，降级跳过该任务的调度注册
            try:
                await monitor_service.ensure_indexes()
            except Exception as e:
                logger.critical(f"⛔ 启动期 monitor_service 索引初始化失败（降级跳过监控规则评估）: {e}")
            else:
                scheduler.add_job(
                    monitor_service.run_evaluation,
                    IntervalTrigger(seconds=settings.MONITOR_INTERVAL_SECONDS, timezone=get_tz()),
                    id="monitor_rule_evaluation",
                    name="监控中心规则评估"
                )
                logger.info(f"⏱ 监控中心规则评估已启动: 每 {settings.MONITOR_INTERVAL_SECONDS}s")

        # 止损自动执行（A：跌破持仓止损位自动市价卖出；仅交易时段在函数内部生效）
        if settings.STOP_LOSS_AUTO_EXECUTE_ENABLED:
            from app.services.plan_service import scan_stop_loss_auto_execute
            scheduler.add_job(
                scan_stop_loss_auto_execute,
                IntervalTrigger(seconds=settings.MONITOR_INTERVAL_SECONDS, timezone=get_tz()),
                id="stop_loss_auto_execute",
                name="止损自动执行（跌破止损位自动卖出）",
            )
            logger.info(f"⏱ 止损自动执行已启动: 每 {settings.MONITOR_INTERVAL_SECONDS}s（仅交易时段生效）")

        # Tushare统一数据同步任务配置
        logger.info("🔄 配置Tushare统一数据同步任务...")

        if settings.TUSHARE_UNIFIED_ENABLED:
            # --- 方案 B-1：删除 tushare_basic_info_sync（每天 02:00）
            # 原因：与 basics_sync_service（每天 06:30 多源版）做同一件事：
            # 从 Tushare 拉 stock_list + daily_basic 写 stock_basic_info 表。
            # 保留 basics_sync_service（多源 fallback 更健壮），删掉这个重复版本。

            # --- 方案 B-2：删除 tushare_quotes_sync（盘中每分钟）
            # 原因：与 quotes_ingestion_service（每 1 分钟 interval 版）功能重复，
            # 且历史运行记录显示一直是 paused（tushare_quotes_sync_enabled=false），
            # 实际行情入库走的是 quotes_ingestion_service。

            # 历史数据同步任务（核心保留：日K同步的主来源）
            # 尾部串行执行：每日估值（service 内部已串行）+ 数据完整性检查（run_data_integrity_check）。
            # 原独立 data_integrity_check(00:30) cron 已合并至此，避免长任务撞车、保证执行顺序。
            async def run_tushare_historical_sync_with_integrity():
                """历史同步完成后串行执行数据完整性检查（每日估值已在 service 内部串行）"""
                result = await run_tushare_historical_sync(incremental=True)
                if settings.DATA_INTEGRITY_CHECK_ENABLED:
                    try:
                        await run_data_integrity_check()
                    except Exception as e:
                        logger.warning(f"⚠️ 历史同步尾部数据完整性检查失败（不影响历史同步结果）: {e}")
                return result

            if settings.TUSHARE_HISTORICAL_SYNC_ENABLED:
                scheduler.add_job(
                    run_tushare_historical_sync_with_integrity,
                    cron_trigger(settings.TUSHARE_HISTORICAL_SYNC_CRON, timezone=get_tz()),
                    id="tushare_historical_sync",
                    name="历史数据同步（Tushare，含估值+完整性检查）",
                )
                logger.info(f"📊 Tushare历史数据同步已配置（尾部串行估值+完整性检查）: {settings.TUSHARE_HISTORICAL_SYNC_CRON}")
            else:
                logger.info(f"⏭️ Tushare历史数据同步跳过（未启用）: {settings.TUSHARE_HISTORICAL_SYNC_CRON}")

            # 财务数据同步任务（含分红送配：合并为单任务串行执行，减少任务数量）
            # 财务与分红同为低频周更，拆成两个任务会造成任务列表冗余；此处合并为一次执行。
            if settings.TUSHARE_FINANCIAL_SYNC_ENABLED:
                async def run_tushare_financial_dividend_sync():
                    """合并执行财务+分红同步（串行，避免 scheduler 任务数量膨胀）"""
                    try:
                        from app.worker.tushare_sync_service import (
                            run_tushare_dividend_sync,
                            run_tushare_financial_sync,
                        )
                        await run_tushare_financial_sync()
                        if settings.TUSHARE_DIVIDEND_SYNC_ENABLED:
                            await run_tushare_dividend_sync()
                        return {"financial": True, "dividend": settings.TUSHARE_DIVIDEND_SYNC_ENABLED}
                    except Exception as e:
                        logger.error(f"❌ 财务+分红合并同步失败: {e}")
                        raise

                scheduler.add_job(
                    run_tushare_financial_dividend_sync,
                    cron_trigger(settings.TUSHARE_FINANCIAL_SYNC_CRON, timezone=get_tz()),
                    id="tushare_financial_sync",
                    name="财务+分红数据同步（Tushare）"
                )
                logger.info(f"💰 Tushare财务+分红合并同步已配置: {settings.TUSHARE_FINANCIAL_SYNC_CRON}")
            else:
                logger.info(f"⏭️ Tushare财务数据同步跳过（未启用）: {settings.TUSHARE_FINANCIAL_SYNC_CRON}")

            # 每日估值/市值数据同步（已合并进历史同步任务尾部串行执行，不再单独注册）
            # 兜底：若历史同步被禁用，则保留独立任务以免估值数据缺失。
            if settings.TUSHARE_DAILY_BASIC_SYNC_ENABLED and not settings.TUSHARE_HISTORICAL_SYNC_ENABLED:
                scheduler.add_job(
                    run_tushare_daily_basic_sync,
                    cron_trigger(settings.TUSHARE_DAILY_BASIC_SYNC_CRON, timezone=get_tz()),
                    id="tushare_daily_basic_sync",
                    name="每日估值数据同步（Tushare）",
                    kwargs={"days_back": settings.TUSHARE_DAILY_BASIC_SYNC_DAYS_BACK}
                )
                logger.info(f"📈 Tushare每日估值数据同步已配置（独立任务，历史同步禁用兜底）: {settings.TUSHARE_DAILY_BASIC_SYNC_CRON}")
            elif settings.TUSHARE_DAILY_BASIC_SYNC_ENABLED:
                logger.info("📈 Tushare每日估值数据同步已合并进历史同步任务（23:00串行）")

            # 每日资金流同步（Tushare moneyflow，盘后 19:30；供「个股分析」时间轴历史资金帧）
            if settings.TUSHARE_DAILY_MONEYFLOW_SYNC_ENABLED:
                scheduler.add_job(
                    run_tushare_daily_moneyflow_sync,
                    cron_trigger(settings.TUSHARE_DAILY_MONEYFLOW_SYNC_CRON, timezone=get_tz()),
                    id="tushare_daily_moneyflow_sync",
                    name="每日资金流同步（Tushare）",
                    kwargs={"days_back": 45},
                )
                logger.info(f"💰 Tushare每日资金流同步已配置: {settings.TUSHARE_DAILY_MONEYFLOW_SYNC_CRON}")
            else:
                logger.info("⏭️ Tushare每日资金流同步跳过（未启用）")

            # 数据源状态检查已合并进 basics_sync_service（每日基础信息同步尾部串行），
            # 不再单独注册 tushare_status_check，减少一个独立调度条目。
            if settings.TUSHARE_STATUS_CHECK_ENABLED:
                logger.info("🔍 Tushare状态检查已合并进基础信息同步任务（06:30尾部串行）")
            else:
                logger.info("⏭️ Tushare状态检查跳过（未启用）")
        else:
            logger.info("⏭️ Tushare统一数据源未启用，跳过Tushare定时任务注册（仅保留基础同步服务 basics_sync_service）")

        # AKShare统一数据同步任务配置
        logger.info("🔄 配置AKShare统一数据同步任务...")

        # 🐛 精简方案-A：未启用就不注册（原 add_job + pause_job 导致 /tasks 出现 5 个永远 paused 的任务）
        if settings.AKSHARE_UNIFIED_ENABLED:
            # 基础信息同步任务
            if settings.AKSHARE_BASIC_INFO_SYNC_ENABLED:
                scheduler.add_job(
                    run_akshare_basic_info_sync,
                    cron_trigger(settings.AKSHARE_BASIC_INFO_SYNC_CRON, timezone=get_tz()),
                    id="akshare_basic_info_sync",
                    name="股票基础信息同步（AKShare）",
                    kwargs={"force_update": False}
                )
                logger.info(f"📅 AKShare基础信息同步已配置: {settings.AKSHARE_BASIC_INFO_SYNC_CRON}")
            else:
                logger.info(f"⏭️ AKShare基础信息同步跳过（未启用）: {settings.AKSHARE_BASIC_INFO_SYNC_CRON}")

            # 实时行情同步任务
            if settings.AKSHARE_QUOTES_SYNC_ENABLED:
                scheduler.add_job(
                    run_akshare_quotes_sync,
                    cron_trigger(settings.AKSHARE_QUOTES_SYNC_CRON, timezone=get_tz()),
                    id="akshare_quotes_sync",
                    name="实时行情同步（AKShare）"
                )
                logger.info(f"📈 AKShare行情同步已配置: {settings.AKSHARE_QUOTES_SYNC_CRON}")
            else:
                logger.info(f"⏭️ AKShare行情同步跳过（未启用）: {settings.AKSHARE_QUOTES_SYNC_CRON}")

            # 历史数据同步任务
            if settings.AKSHARE_HISTORICAL_SYNC_ENABLED:
                scheduler.add_job(
                    run_akshare_historical_sync,
                    cron_trigger(settings.AKSHARE_HISTORICAL_SYNC_CRON, timezone=get_tz()),
                    id="akshare_historical_sync",
                    name="历史数据同步（AKShare）",
                    kwargs={"incremental": True}
                )
                logger.info(f"📊 AKShare历史数据同步已配置: {settings.AKSHARE_HISTORICAL_SYNC_CRON}")
            else:
                logger.info(f"⏭️ AKShare历史数据同步跳过（未启用）: {settings.AKSHARE_HISTORICAL_SYNC_CRON}")

            # 财务数据同步任务
            if settings.AKSHARE_FINANCIAL_SYNC_ENABLED:
                scheduler.add_job(
                    run_akshare_financial_sync,
                    cron_trigger(settings.AKSHARE_FINANCIAL_SYNC_CRON, timezone=get_tz()),
                    id="akshare_financial_sync",
                    name="财务数据同步（AKShare）"
                )
                logger.info(f"💰 AKShare财务数据同步已配置: {settings.AKSHARE_FINANCIAL_SYNC_CRON}")
            else:
                logger.info(f"⏭️ AKShare财务数据同步跳过（未启用）: {settings.AKSHARE_FINANCIAL_SYNC_CRON}")

            # 状态检查任务
            if settings.AKSHARE_STATUS_CHECK_ENABLED:
                scheduler.add_job(
                    run_akshare_status_check,
                    cron_trigger(settings.AKSHARE_STATUS_CHECK_CRON, timezone=get_tz()),
                    id="akshare_status_check",
                    name="数据源状态检查（AKShare）"
                )
                logger.info(f"🔍 AKShare状态检查已配置: {settings.AKSHARE_STATUS_CHECK_CRON}")
            else:
                logger.info(f"⏭️ AKShare状态检查跳过（未启用）: {settings.AKSHARE_STATUS_CHECK_CRON}")
        else:
            logger.info("⏭️ AKShare统一数据源未启用，跳过所有AKShare定时任务注册")

        # BaoStock统一数据同步任务配置
        logger.info("🔄 配置BaoStock统一数据同步任务...")

        if settings.BAOSTOCK_UNIFIED_ENABLED:
            # 基础信息同步任务
            if settings.BAOSTOCK_BASIC_INFO_SYNC_ENABLED:
                scheduler.add_job(
                    run_baostock_basic_info_sync,
                    cron_trigger(settings.BAOSTOCK_BASIC_INFO_SYNC_CRON, timezone=get_tz()),
                    id="baostock_basic_info_sync",
                    name="股票基础信息同步（BaoStock）"
                )
                logger.info(f"📋 BaoStock基础信息同步已配置: {settings.BAOSTOCK_BASIC_INFO_SYNC_CRON}")
            else:
                logger.info(f"⏭️ BaoStock基础信息同步跳过（未启用）: {settings.BAOSTOCK_BASIC_INFO_SYNC_CRON}")

            # 日K线同步任务（注意：BaoStock不支持实时行情）
            if settings.BAOSTOCK_DAILY_QUOTES_SYNC_ENABLED:
                scheduler.add_job(
                    run_baostock_daily_quotes_sync,
                    cron_trigger(settings.BAOSTOCK_DAILY_QUOTES_SYNC_CRON, timezone=get_tz()),
                    id="baostock_daily_quotes_sync",
                    name="日K线数据同步（BaoStock）"
                )
                logger.info(f"📈 BaoStock日K线同步已配置: {settings.BAOSTOCK_DAILY_QUOTES_SYNC_CRON} (注意：BaoStock不支持实时行情)")
            else:
                logger.info(f"⏭️ BaoStock日K线同步跳过（未启用）: {settings.BAOSTOCK_DAILY_QUOTES_SYNC_CRON}")

            # 历史数据同步任务
            if settings.BAOSTOCK_HISTORICAL_SYNC_ENABLED:
                scheduler.add_job(
                    run_baostock_historical_sync,
                    cron_trigger(settings.BAOSTOCK_HISTORICAL_SYNC_CRON, timezone=get_tz()),
                    id="baostock_historical_sync",
                    name="历史数据同步（BaoStock）"
                )
                logger.info(f"📊 BaoStock历史数据同步已配置: {settings.BAOSTOCK_HISTORICAL_SYNC_CRON}")
            else:
                logger.info(f"⏭️ BaoStock历史数据同步跳过（未启用）: {settings.BAOSTOCK_HISTORICAL_SYNC_CRON}")

            # 状态检查任务
            if settings.BAOSTOCK_STATUS_CHECK_ENABLED:
                scheduler.add_job(
                    run_baostock_status_check,
                    cron_trigger(settings.BAOSTOCK_STATUS_CHECK_CRON, timezone=get_tz()),
                    id="baostock_status_check",
                    name="数据源状态检查（BaoStock）"
                )
                logger.info(f"🔍 BaoStock状态检查已配置: {settings.BAOSTOCK_STATUS_CHECK_CRON}")
            else:
                logger.info(f"⏭️ BaoStock状态检查跳过（未启用）: {settings.BAOSTOCK_STATUS_CHECK_CRON}")
        else:
            logger.info("⏭️ BaoStock统一数据源未启用，跳过所有BaoStock定时任务注册")

        # ==================== 数据完整性检查定时任务 ====================
        logger.info("🔄 配置数据完整性检查任务...")

        async def run_data_integrity_check():
            """APScheduler任务：数据完整性检查与自动补数"""
            try:
                from app.services.data_integrity_service import get_data_integrity_service
                service = await get_data_integrity_service()
                result = await service.check_historical_completeness(
                    auto_remediate=settings.DATA_INTEGRITY_AUTO_REMEDIATE,
                    remediate_source=settings.DATA_INTEGRITY_REMEDIATE_SOURCE,
                )
                logger.info(
                    f"🔍 [APScheduler] 数据完整性检查完成: "
                    f"状态={result.get('status')}, "
                    f"交易日期={result.get('trade_date')}, "
                    f"期望={result.get('expected_count')}, "
                    f"实际={result.get('actual_count')}, "
                    f"缺失={result.get('missing_count')}, "
                    f"补数={result.get('remediated_count')}"
                )
                return result
            except Exception as e:
                logger.error(f"❌ [APScheduler] 数据完整性检查失败: {e}")
                raise

        # 数据完整性检查任务：已合并进历史同步任务（run_tushare_historical_sync_with_integrity）尾部串行执行。
        # 兜底：若历史同步被禁用，则保留独立 cron，以免完整性检查缺失。
        _integrity_merged = settings.TUSHARE_UNIFIED_ENABLED and settings.TUSHARE_HISTORICAL_SYNC_ENABLED
        if _integrity_merged:
            if settings.DATA_INTEGRITY_CHECK_ENABLED:
                logger.info(f"🔍 数据完整性检查已合并进历史同步任务（{settings.TUSHARE_HISTORICAL_SYNC_CRON} 串行执行）")
            else:
                logger.info("⏭️ 数据完整性检查未启用")
        elif settings.DATA_INTEGRITY_CHECK_ENABLED:
            scheduler.add_job(
                run_data_integrity_check,
                cron_trigger(settings.DATA_INTEGRITY_CHECK_CRON, timezone=get_tz()),
                id="data_integrity_check",
                name="数据完整性检查与自动补数",
            )
            logger.info(f"🔍 数据完整性检查已配置（独立任务，历史同步禁用兜底）: {settings.DATA_INTEGRITY_CHECK_CRON}")
        else:
            logger.info(f"⏭️ 数据完整性检查未启用（未注册）: {settings.DATA_INTEGRITY_CHECK_CRON}")

        # 数据健康巡检任务（每日扫描重复率/覆盖率/新鲜度 → data_metrics）
        if settings.DATA_HEALTH_CHECK_ENABLED:
            from app.worker.data_health_service import run_data_health_check

            scheduler.add_job(
                run_data_health_check,
                cron_trigger(settings.DATA_HEALTH_CHECK_CRON, timezone=get_tz()),
                id="data_health_check",
                name="数据健康巡检（重复率/覆盖率/新鲜度）",
            )
            logger.info(f"🔍 数据健康巡检已配置: {settings.DATA_HEALTH_CHECK_CRON}")
        else:
            logger.info("⏭️ 数据健康巡检未启用（未注册）")

        # 新闻数据同步任务配置
        logger.info("🔄 配置新闻数据同步任务...")

        from app.worker.news_data_sync_service import get_news_data_sync_service

        async def run_news_sync():
            """运行新闻同步任务 - 同步自选股新闻和市场新闻（统一使用NewsDataSyncService）"""
            try:
                # 🔥 修复：移除「8:00-20:00 时段门控」。
                # 原门控在非有效时段直接 return，但 apscheduler/scheduler_service 仍将其记录为
                # success（耗时 0.00s），导致「一键更新」误报"所有数据都已更新"而新闻实际未同步。
                # 若改为抛异常记 failed，又会被连续失败 3 次的自动停用机制误停任务。
                # 故直接移除门控，让定时（每2小时）与手动触发都真实执行抓取（抓取有 per-source
                # 数量上限与超时保护，去重幂等，I/O 可控）。
                logger.info("📰 开始新闻数据同步（自选股 + 市场新闻）...")
                
                sync_service = await get_news_data_sync_service()
                
                # 1. 同步自选股新闻（多数据源）
                try:
                    from app.services.favorites_service import favorites_service
                    favorites = await favorites_service.get_user_favorites("guest")
                    favorite_codes = [fav.get("stock_code", "") for fav in favorites if fav.get("stock_code")]
                    
                    if favorite_codes:
                        logger.info(f"📋 开始同步 {len(favorite_codes)} 只自选股新闻...")
                        total_saved = 0
                        for code in favorite_codes:
                            try:
                                result = await asyncio.wait_for(
                                    sync_service.sync_stock_news(
                                        symbol=code,
                                        data_sources=["akshare", "tushare", "realtime"],
                                        hours_back=24,
                                        max_news_per_source=settings.NEWS_SYNC_MAX_PER_SOURCE
                                    ),
                                    timeout=NEWS_STOCK_FETCH_TIMEOUT,
                                )
                                total_saved += result.successful_saves
                            except asyncio.TimeoutError:
                                logger.warning(
                                    f"⏱️ 自选股 {code} 新闻同步超时（>{NEWS_STOCK_FETCH_TIMEOUT}s），跳过"
                                )
                            except Exception as e:
                                logger.warning(f"⚠️ 自选股 {code} 新闻同步失败: {e}")
                        logger.info(f"✅ 自选股新闻同步完成: 共保存{total_saved}条")
                    else:
                        logger.info("ℹ️  没有自选股，跳过自选股新闻同步")
                except Exception as e:
                    logger.error(f"❌ 自选股新闻同步异常: {e}")
                
                # 2. 同步市场新闻（多数据源）
                try:
                    market_result = await asyncio.wait_for(
                        sync_service.sync_market_news(
                            data_sources=["akshare", "tushare", "realtime"],
                            hours_back=24,
                            max_news_per_source=settings.NEWS_SYNC_MAX_PER_SOURCE
                        ),
                        timeout=NEWS_MARKET_FETCH_TIMEOUT,
                    )
                    logger.info(
                        f"✅ 市场新闻同步完成: "
                        f"成功保存{market_result.successful_saves}条, "
                        f"失败{market_result.failed_saves}条, "
                        f"去重跳过{market_result.duplicate_skipped}条"
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        f"⏱️ 市场新闻同步超时（>{NEWS_MARKET_FETCH_TIMEOUT}s），跳过本次"
                    )
                except Exception as e:
                    logger.error(f"❌ 市场新闻同步异常: {e}")
                
            except Exception as e:
                logger.error(f"❌ 新闻同步失败: {e}", exc_info=True)

        # ==================== 港股/美股数据配置 ====================
        # 港股和美股采用按需获取+缓存模式，不再配置定时同步任务
        logger.info("🇭🇰 港股数据采用按需获取+缓存模式")
        logger.info("🇺🇸 美股数据采用按需获取+缓存模式")

        scheduler.add_job(
            run_news_sync,
            cron_trigger(settings.NEWS_SYNC_CRON, timezone=get_tz()),
            id="news_sync",
            name="新闻数据同步（自选股 + 市场新闻）"
        )
        if not settings.NEWS_SYNC_ENABLED:
            scheduler.pause_job("news_sync")
            logger.info(f"⏸️ 新闻数据同步已添加但暂停: {settings.NEWS_SYNC_CRON}")
        else:
            logger.info(f"📰 新闻数据同步已配置（自选股 + 市场新闻）: {settings.NEWS_SYNC_CRON}")

        # ==================== 散户策略定时任务（退出扫描 + 环境检测） ====================
        try:
            from app.services.retail.scheduler_jobs import register_retail_jobs
            register_retail_jobs(scheduler, settings)
            logger.info("✅ 散户策略定时任务注册完成")
        except Exception as e:
            logger.error(f"🚨 散户策略定时任务注册失败，退出信号扫描/预警检查等功能将不可用: {e}", exc_info=True)

        # ==================== 交易驾驶舱定时任务（积累区盘后扫描） ====================
        try:
            from app.services.retail.scheduler_jobs import register_cockpit_jobs
            register_cockpit_jobs(scheduler, settings)
            logger.info("✅ 交易驾驶舱定时任务注册完成")
        except Exception as e:
            logger.error(f"🚨 交易驾驶舱定时任务注册失败，积累区盘后扫描将不可用: {e}", exc_info=True)

        # ==================== 宏观快扫（盘前）：交易日 8:15 生成并落库 ====================
        # 设计文档《第六章·交易工具与日常流程》§5.5：调度 交易日 8:15 自动生成落库。
        # 职责解耦（从根上保证「宏观就绪」）：
        # - 8:15 macro_daily_scan 只负责快照落库（build_macro_snapshot 已并行有界化，
        #   score_macro 对空数据安全 → 数据不足也落库），宏观就绪与候选池/计划彻底解耦；
        # - 9:00 macro_scan_plan 才做候选池冷算 + 当日计划快照，失败只影响计划成品、
        #   不影响宏观；快照缺失时 plan_generation_service 自带「未就绪快速降级」。
        # 任务内部自判交易日（复用 trading_time.is_trading_day）。
        try:
            async def run_macro_daily_scan():
                try:
                    from app.utils.timezone import now_tz
                    from app.utils.trading_time import is_trading_day
                    if not is_trading_day(now_tz()):
                        logger.info("⏭️ 非交易日，跳过宏观快扫")
                        return
                    from app.services.macro import macro_service
                    snap = await macro_service.refresh_macro_snapshot()
                    rule = snap.get("rule") or {}
                    logger.info(
                        f"🌅 [APScheduler] 宏观快扫完成: date={snap.get('date')}, "
                        f"方向={rule.get('direction')}, 置信度={rule.get('confidence')}%, "
                        f"指数={len(snap.get('indices', []))}, 日历={len(snap.get('calendar', []))}, "
                        f"LLM={'可用' if snap.get('llm_available') else '降级'}"
                    )
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 宏观快扫失败: {e}", exc_info=True)

            scheduler.add_job(
                run_macro_daily_scan,
                cron_trigger("15 8 * * 1-5", timezone=get_tz()),
                id="macro_daily_scan",
                name="宏观快扫（盘前8:15自动生成）",
                replace_existing=True,
            )
            logger.info("✅ 宏观快扫定时任务已注册: 工作日 8:15（仅快照落库）")

            async def run_macro_scan_plan():
                """9:00 候选池冷算 + 当日计划快照（与宏观快照解耦，独立失败互不影响）。"""
                try:
                    from app.utils.timezone import now_tz
                    from app.utils.trading_time import is_trading_day
                    if not is_trading_day(now_tz()):
                        logger.info("⏭️ 非交易日，跳过当日候选池/计划快照")
                        return
                    # 计算并持久化「当日候选快照」：让「当日计划生成」退化为纯读取，
                    # 不再现场全量重算候选池（实测冷算 ~40-50s）。冷算主体在后台执行，
                    # 不阻塞任何用户请求；下次点击生成只读库 + 秒级装配。
                    from app.services.candidate_pool import candidate_pool_service
                    snap = await candidate_pool_service.compute_daily_candidate_snapshot(
                        top_n=10, per_industry=5, limit=20,
                    )
                    logger.info(
                        f"✅ [APScheduler] 当日候选快照已持久化: as_of={snap.get('as_of')}, "
                        f"个股{len((snap.get('overview') or {}).get('items', []))}只"
                        f"（计划生成改为纯读取）"
                    )
                    # 行业方向预测 → 个股行业硬绑定 → 计划装配，直接落「今日计划快照」，
                    # 用户打开作战室 GET /daily-plan/today 即见成品，无需点击生成。
                    from app.services.plan_generation_service import (
                        generate_daily_plan,
                        persist_daily_plan_snapshot,
                    )
                    plan = await generate_daily_plan(user_id=None)
                    await persist_daily_plan_snapshot(plan)
                    logger.info(
                        f"✅ [APScheduler] 当日计划快照已生成: "
                        f"行业{len(plan.get('industries') or [])}个, "
                        f"候选{plan.get('candidates_count', 0)}条（作战室打开即读）"
                    )
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 当日候选池/计划快照失败: {e}", exc_info=True)

            scheduler.add_job(
                run_macro_scan_plan,
                cron_trigger("0 9 * * 1-5", timezone=get_tz()),
                id="macro_scan_plan",
                name="当日候选池与计划快照（9:00生成）",
                replace_existing=True,
            )
            logger.info("✅ 当日候选池/计划快照定时任务已注册: 工作日 9:00")
        except Exception as e:
            logger.error(f"🚨 宏观快扫定时任务注册失败: {e}", exc_info=True)

        # ==================== 盘后全市场三买三卖扫描落库（信号跟踪） ====================
        # 设计文档「盘后 Step2 信号扫描落库」：16:00 收盘后全市场扫描一次，
        # 把买点信号写入 signal_tracking（「次日计划预填」/ 周度「信号有效性」依赖该数据，
        # 不依赖用户手动点击扫描）。任务内部自判交易日。
        try:
            async def run_postmarket_signal_scan():
                try:
                    from app.utils.timezone import now_tz
                    from app.utils.trading_time import is_trading_day
                    if not is_trading_day(now_tz()):
                        logger.info("⏭️ 非交易日，跳过盘后全市场信号扫描")
                        return
                    from app.services.signal_tracking_service import save_scan_signals
                    from app.services.three_buys_three_sells_service import (
                        get_three_buys_three_sells_service,
                    )
                    svc = get_three_buys_three_sells_service()
                    result = await svc.scan_three_buys_three_sells({"top_n": 30, "limit": 20})
                    await save_scan_signals(result.get("items") or [])
                    logger.info(
                        f"✅ [APScheduler] 盘后全市场信号扫描完成: 命中 {result.get('total')} 只, "
                        f"扫描 {result.get('scanned_count')} 只, 信号已落库"
                    )
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 盘后全市场信号扫描失败: {e}", exc_info=True)

            scheduler.add_job(
                run_postmarket_signal_scan,
                cron_trigger("0 16 * * 1-5", timezone=get_tz()),
                id="postmarket_signal_scan",
                name="盘后全市场信号扫描落库（16:00）",
                replace_existing=True,
            )
            logger.info("✅ 盘后全市场信号扫描任务已注册: 工作日 16:00")
        except Exception as e:
            logger.error(f"🚨 盘后全市场信号扫描任务注册失败: {e}", exc_info=True)

        # ==================== 信号跟踪有效性回填（每日盘后） ====================
        # 设计文档 P1（§4 缺口1）：每日回填「触发已满 5 个交易日」的信号实际表现，
        # 供周度复盘验证信号有效性。任务内部自判交易日。
        try:
            async def run_signal_backfill():
                try:
                    from app.utils.timezone import now_tz
                    from app.utils.trading_time import is_trading_day
                    if not is_trading_day(now_tz()):
                        logger.info("⏭️ 非交易日，跳过信号有效性回填")
                        return
                    from app.services.signal_tracking_service import backfill_due_signals
                    filled = await backfill_due_signals()
                    logger.info(f"🔄 [APScheduler] 信号有效性回填完成: {filled} 条")
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 信号有效性回填失败: {e}", exc_info=True)

            scheduler.add_job(
                run_signal_backfill,
                cron_trigger("30 21 * * 1-5", timezone=get_tz()),
                id="signal_tracking_backfill",
                name="信号跟踪有效性回填（盘后21:30自动）",
                replace_existing=True,
            )
            logger.info("✅ 信号跟踪有效性回填任务已注册: 工作日 21:30")
        except Exception as e:
            logger.error(f"🚨 信号跟踪有效性回填任务注册失败: {e}", exc_info=True)

        # ==================== 周度复盘自动生成（周五盘后） ====================
        # 设计文档 P3（§4 缺口3）：每周五 17:30 盘后为所有用户自动生成本周复盘
        # （定量统计 vs 沪深300 + 持仓全红率 + 信号有效性），落库 weekly_reviews。
        try:
            async def run_weekly_review():
                try:
                    from app.core.database import get_mongo_db
                    from app.services.weekly_review_service import generate_weekly_review
                    from app.utils.timezone import now_tz
                    from app.utils.trading_time import is_trading_day
                    if not is_trading_day(now_tz()):
                        logger.info("⏭️ 非交易日，跳过周度复盘自动生成")
                        return
                    db = get_mongo_db()
                    user_ids = []
                    cursor = db["users"].find({}, {"_id": 1})
                    async for u in cursor:
                        user_ids.append(str(u["_id"]))
                    for uid in user_ids:
                        try:
                            await generate_weekly_review(uid)
                        except Exception as e:
                            logger.error(f"❌ [APScheduler] 周度复盘生成失败 user={uid}: {e}", exc_info=True)
                    logger.info(f"🔄 [APScheduler] 周度复盘自动生成完成: {len(user_ids)} 个用户")
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 周度复盘自动生成任务失败: {e}", exc_info=True)

            scheduler.add_job(
                run_weekly_review,
                cron_trigger("30 17 * * 5", timezone=get_tz()),
                id="weekly_review_auto",
                name="周度复盘自动生成（周五盘后17:30）",
                replace_existing=True,
            )
            logger.info("✅ 周度复盘自动生成任务已注册: 周五 17:30")
        except Exception as e:
            logger.error(f"🚨 周度复盘自动生成任务注册失败: {e}", exc_info=True)

        # ==================== ETF Radar 盘中采集（行业ETF资金流雷达） ====================
        # 工作日盘中每30分钟采集一次全量ETF资金流快照（~19s），写入 etf_radar_snapshot，
        # 前端 /api/etf-radar/summary 读最新快照秒回。任务内部自判交易日/时段。
        # 频率 10min→15min→30min 降频：快照用于当日资金流趋势展示，30分钟粒度仍平滑。
        try:
            from app.services.etf_radar.etf_radar_service import get_etf_radar_service

            async def run_etf_radar_collect():
                svc = get_etf_radar_service()
                result = await svc.collect_and_save()
                logger.info(
                    f"📡 [APScheduler] ETF Radar 采集完成: as_of={result.get('as_of')}, "
                    f"行业数={result.get('industry_count')}, 成功={result.get('success')}"
                )
                return result

            scheduler.add_job(
                run_etf_radar_collect,
                cron_trigger("*/30 9-15 * * 1-5", timezone=get_tz()),
                id="etf_radar_collect",
                name="ETF雷达盘中采集（每30分钟）",
                replace_existing=True,
            )
            logger.info("✅ ETF Radar 盘中采集任务已注册: 工作日 9:00-15:00 每30分钟")
        except Exception as e:
            logger.error(f"🚨 ETF Radar 盘中采集任务注册失败: {e}", exc_info=True)

        # ==================== 常用策略收盘定格（15:00-15:30 可成交决策窗口） ====================
        # 交易日 15:05 用最新已入库日K预计算全市场「常用策略」EOD 结果并写入缓存，
        # 使得 15:00-15:30 收盘定格窗口内打开页面即可立即看到权威结果（指导以收盘价成交）。
        # 用本地常量控制频率，不引入 .env 改动。
        _CLOSE_TRIGGER_CRON = "5 15 * * 1-5"   # 周一至周五 15:05（北京时区，get_tz 已换算）
        try:
            from app.strategy_system import screener as _close_screener

            async def run_close_trigger():
                """收盘定格预计算：交易日收盘后跑一次全市场常用策略，缓存权威 EOD 结果。"""
                try:
                    from app.core.database import get_mongo_db_sync as _close_db_sync
                    db = _close_db_sync()
                    result = await asyncio.to_thread(
                        _close_screener.run_all_strategies, db, None, 30, None, False, False
                    )
                    logger.info(
                        f"🧭 [APScheduler] 常用策略收盘定格完成: as_of={result.get('as_of')}, "
                        f"命中策略={len(result.get('strategies', []))}, "
                        f"elapsed_ms={result.get('elapsed_ms')}"
                    )
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 常用策略收盘定格失败: {e}", exc_info=True)

            scheduler.add_job(
                run_close_trigger,
                cron_trigger(_CLOSE_TRIGGER_CRON, timezone=get_tz()),
                id="common_strategy_close_trigger",
                name="常用策略收盘定格预计算",
                replace_existing=True,
            )
            logger.info("✅ 常用策略收盘定格预计算已注册: 工作日 15:05")
        except Exception as e:
            logger.error(f"🚨 常用策略收盘定格预计算注册失败: {e}", exc_info=True)

        # ==================== 当日日线同步（盘中临时 + 收盘正式） ====================
        # 背景：stock_daily_quotes 原先只有 23:00 的逐股增量同步，且 18:30 前
        # _latest_settled_trade_day() 会把「应有数据日」回退到上一交易日，导致当日
        # K 线在收盘后数小时才可见——盘中/收盘后的买卖分析全部基于 T-1，
        # market_quotes 日终校准也因「当日日线覆盖率不足」被跳过。
        # 方案：盘中用实时快照合成临时日线；收盘后一次 pro.daily(trade_date) 拉全市场
        # 官方日线（复用 data_integrity_service 的幂等入库），成功后自动触发日终校准。
        if settings.DAILY_BAR_SYNC_ENABLED:
            from functools import partial

            from app.services.daily_bar_sync_service import run_daily_bar_sync

            async def _run_daily_bar(purpose: str):
                try:
                    result = await run_daily_bar_sync()
                    logger.info(f"📊 [APScheduler] 当日日线同步({purpose})完成: {result}")
                    return result
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 当日日线同步({purpose})失败: {e}", exc_info=True)
                    raise

            scheduler.add_job(
                partial(_run_daily_bar, "intraday"),
                cron_trigger(settings.DAILY_BAR_INTRADAY_CRON, timezone=get_tz()),
                id="daily_bar_intraday_compose",
                name="当日日线-盘中快照合成",
                replace_existing=True,
            )
            scheduler.add_job(
                partial(_run_daily_bar, "official"),
                cron_trigger(settings.DAILY_BAR_OFFICIAL_CRON, timezone=get_tz()),
                id="daily_bar_official_sync",
                name="当日日线-收盘官方同步",
                replace_existing=True,
            )
            # 16:10 / 17:10 补两次：Tushare 日线发布晚于 16:00 时仍有兜底
            scheduler.add_job(
                partial(_run_daily_bar, "official_late"),
                cron_trigger("10 16,17 * * 1-5", timezone=get_tz()),
                id="daily_bar_official_sync_late",
                name="当日日线-收盘官方同步(补)",
                replace_existing=True,
            )
            logger.info(
                f"✅ 当日日线同步已注册: 盘中 {settings.DAILY_BAR_INTRADAY_CRON} / "
                f"收盘 {settings.DAILY_BAR_OFFICIAL_CRON} + 16:10,17:10"
            )

        # ==================== market_quotes 日终校准（收盘后自动执行） ====================
        # 背景（bug-013 数据治理）：盘中最末轮实时采集通常停在 14:59 左右，收盘后若日线
        # 已同步完成而行情不再更新，这些 amount/volume 会永久滞留为盘中累计值（与日线差
        # 1.5%~2%），导致 market_quotes 与 stock_daily_quotes 一致性校验失败。
        # 该任务原仅依赖「非交易时段的容器重启」偶发触发（verify_and_repair/backfill 均在
        # 启动路径且被 _is_trading_time() 门控），无收盘后兜底。此处新增固定定时任务，让
        # 日终校准成为每个交易日收盘后的确定性动作，而非运气驱动。
        # 15:40 已过交易时段判定（is_trading_time 含缓冲期至 15:30），calibrate 会正常执行；
        # 若当日日线尚未同步完成，calibrate_to_daily_close 返回 0 且不设标记，下轮重试。
        _CLOSE_CALIBRATE_CRON = "40 15 * * 1-5"  # 周一至周五 15:40（北京时区）
        try:
            from app.core.database import get_mongo_db as _get_calib_db
            from app.services.quotes_ingestion_service import QuotesIngestionService as _CalibService

            async def run_close_calibrate():
                """收盘后日终校准：清理盘中滞留在 market_quotes 的 14:59 前后快照为日线收盘值。"""
                try:
                    qi = _CalibService()
                    _db = _get_calib_db()
                    _latest = await _db["stock_daily_quotes"].find_one(
                        {"period": "daily"}, sort=[("trade_date", -1)]
                    )
                    latest_td = _latest.get("trade_date") if _latest else None
                    calibrated = await qi.calibrate_to_daily_close(latest_td)
                    logger.info(
                        f"🧭 [APScheduler] 收盘后日终校准完成: latest_td={latest_td}, "
                        f"校准={calibrated} 只股票"
                    )
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 收盘后日终校准失败: {e}", exc_info=True)

            scheduler.add_job(
                run_close_calibrate,
                cron_trigger(_CLOSE_CALIBRATE_CRON, timezone=get_tz()),
                id="market_quotes_close_calibrate",
                name="market_quotes收盘后日终校准",
                replace_existing=True,
            )
            logger.info("✅ market_quotes 收盘后日终校准已注册: 工作日 15:40")
        except Exception as e:
            logger.error(f"🚨 market_quotes 收盘后日终校准注册失败: {e}", exc_info=True)

        # ==================== ΔG 景气度数据季度刷新 ====================
        # 每月1日凌晨5:00从 Tushare fina_indicator 拉取全 A 股最近 8 个季度的财务指标，
        # 计算 ΔG（环比差值）用于戴维斯双杀象限判断。
        # 财报披露时间：Q1季报4月底、Q2中报8月底、Q3季报10月底、Q4年报次年4月底，
        # 每月执行可确保财报披露后及时更新。
        async def run_dg_prosperity_sync():
            """运行 ΔG 景气度数据季度刷新"""
            try:
                from app.services.dg_prosperity_service import get_dg_prosperity_service
                logger.info("📊 [APScheduler] 开始 ΔG 景气度数据季度刷新...")
                service = get_dg_prosperity_service()
                result = await service.refresh_quarterly()
                logger.info(
                    f"📊 [APScheduler] ΔG 景气度刷新完成: "
                    f"更新={result.get('updated_count')}, "
                    f"失败={result.get('failed_count')}, "
                    f"总数={result.get('total_count')}, "
                    f"季度={result.get('quarters')}"
                )
                return result
            except Exception as e:
                logger.error(f"❌ [APScheduler] ΔG 景气度刷新失败: {e}", exc_info=True)
                raise

        scheduler.add_job(
            run_dg_prosperity_sync,
            cron_trigger(settings.DG_PROSPERITY_SYNC_CRON, timezone=get_tz()),
            id="dg_prosperity_sync",
            name="ΔG景气度数据季度刷新",
        )
        if not settings.DG_PROSPERITY_SYNC_ENABLED:
            scheduler.pause_job("dg_prosperity_sync")
            logger.info(f"⏸️ ΔG景气度刷新已添加但暂停: {settings.DG_PROSPERITY_SYNC_CRON}")
        else:
            logger.info(f"📊 ΔG景气度刷新已配置: {settings.DG_PROSPERITY_SYNC_CRON}")

        # 市场数据预热（vibe 大盘看板/短线情绪/概念分析/概念轮动冷启动 5-30s 优化）
        try:
            from app.services.market_data_prewarm import register_prewarm_job
            register_prewarm_job(scheduler)
        except Exception as e:
            logger.error(f"❌ 市场数据预热任务注册失败（忽略）: {e}", exc_info=True)

        # 市场温度指标：收盘后固化当日基线行（供历史分位/宽度曲线；盘中实时点走独立接口）
        try:
            from app.services.market_metrics import ensure_metrics_history, finalize_market_metrics

            async def _finalize_market_metrics():
                try:
                    await ensure_metrics_history()
                    await finalize_market_metrics()
                except Exception as e:
                    logger.error(f"❌ 市场温度指标固化失败: {e}", exc_info=True)

            scheduler.add_job(
                _finalize_market_metrics,
                CronTrigger(hour=19, minute=50, timezone=get_tz()),
                id="market_metrics_finalize",
                name="市场温度指标固化（收盘后）",
                replace_existing=True,
            )
            logger.info("📊 市场温度指标固化任务已注册: 19:50")
        except Exception as e:
            logger.error(f"❌ 市场温度指标任务注册失败（忽略）: {e}", exc_info=True)

        # 统一交易日历：每日刷新 + 启动装载（is_trading_day / 交易日序列统一走权威日历）
        try:
            import asyncio as _asyncio

            from app.services.trade_calendar_service import ensure_trade_calendar_loaded

            async def _refresh_trade_calendar():
                try:
                    await ensure_trade_calendar_loaded(refresh=True)
                except Exception as e:
                    logger.error(f"❌ 交易日历刷新失败（忽略）: {e}")

            scheduler.add_job(
                _refresh_trade_calendar,
                CronTrigger(hour=2, minute=5, timezone=get_tz()),
                id="trade_calendar_refresh",
                name="交易日历每日刷新（Tushare trade_cal）",
                replace_existing=True,
            )

            async def _load_trade_calendar_startup():
                await _asyncio.sleep(5)
                try:
                    await ensure_trade_calendar_loaded()
                except Exception as e:
                    logger.warning(f"交易日历启动装载失败（降级规则判定）: {type(e).__name__}: {str(e)[:100]}")

            import contextlib as _contextlib

            with _contextlib.suppress(RuntimeError):
                _asyncio.get_running_loop().create_task(_load_trade_calendar_startup())
            logger.info("📅 交易日历刷新任务已注册（每日 02:05，启动 5s 装载）")
        except Exception as e:
            logger.error(f"❌ 交易日历任务注册失败（忽略）: {e}", exc_info=True)

        # 研报雷达：每日 Tushare report_rc 全市场快照（Tushare 限频 1 次/分钟，仅此一处调用）
        try:
            import asyncio as _asyncio_snapshot

            from app.services.research_radar_service import snapshot_tushare_reports

            async def _snapshot_research_reports():
                try:
                    from datetime import timedelta as _td

                    end = now_tz().date()
                    start = end - _td(days=7)
                    result = await _asyncio_snapshot.to_thread(
                        snapshot_tushare_reports,
                        start_date=start.strftime("%Y%m%d"),
                        end_date=end.strftime("%Y%m%d"),
                    )
                    logger.info(f"📄 [APScheduler] 研报快照完成: {result}")
                except Exception as e:
                    logger.error(f"❌ [APScheduler] 研报快照失败: {e}", exc_info=True)

            scheduler.add_job(
                _snapshot_research_reports,
                CronTrigger(hour=20, minute=10, timezone=get_tz()),
                id="research_report_snapshot",
                name="研报雷达·Tushare 研报快照",
                replace_existing=True,
            )
            logger.info("📄 研报雷达研报快照任务已注册: 20:10")
        except Exception as e:
            logger.error(f"❌ 研报快照任务注册失败（忽略）: {e}", exc_info=True)

        # 研报雷达：启动预热（缓存为空时后台构建默认榜，避免首个用户等 16s）
        try:
            from datetime import timedelta as _timedelta

            from app.services.research_radar_service import get_research_radar as _get_research_radar

            async def _warm_research_radar():
                for _sc in ("stock", "industry", "macro"):
                    try:
                        await _get_research_radar(_sc, 3)
                    except Exception as e:
                        logger.warning(f"研报雷达预热 {_sc} 失败: {e}")

            scheduler.add_job(
                _warm_research_radar,
                "date",
                run_date=now_tz() + _timedelta(seconds=25),
                id="research_radar_warmup",
                replace_existing=True,
            )
            logger.info("📄 研报雷达启动预热任务已注册: 25s 后")
        except Exception as e:
            logger.warning(f"研报雷达预热任务注册失败（忽略）: {e}")

        # 设置调度器实例到服务中，以便API可以管理任务
        # 注意：必须在 scheduler.start() 之前设置，避免 start 与 set 之间的窗口期 API 无可用实例
        set_scheduler_instance(scheduler)

        scheduler.start()

        # 🔥 bug-018：APScheduler 内存 job store 不会补跑启动前错过的 cron job。
        # 场景：后端于工作日 20:00 才启动（容器重建、服务重启等），已错过当日历史同步 cron（18:30/19:30/20:30/21:30），
        # 导致当日日K无法同步，Dashboard 数据新鲜度显示"历史K线过期 1 天"直到次日 cron 才会修复。
        # 修复：启动时若当天为工作日且当前时间已过 cron 时间，则立即跑一次增量同步（延迟 30s，等初始化完成后）。
        try:
            from datetime import timedelta

            _now = now_tz()
            _tz = get_tz()
            # 需要补跑的 (job_id, cron_expr, run_func, kwargs)
            _catchup_candidates = []
            if settings.TUSHARE_UNIFIED_ENABLED and settings.TUSHARE_HISTORICAL_SYNC_ENABLED:
                _catchup_candidates.append(
                    ("tushare_historical_sync_catchup", settings.TUSHARE_HISTORICAL_SYNC_CRON,
                     run_tushare_historical_sync, {"incremental": True})
                )
            if settings.AKSHARE_UNIFIED_ENABLED and settings.AKSHARE_HISTORICAL_SYNC_ENABLED:
                _catchup_candidates.append(
                    ("akshare_historical_sync_catchup", settings.AKSHARE_HISTORICAL_SYNC_CRON,
                     run_akshare_historical_sync, {"incremental": True})
                )
            if settings.BAOSTOCK_UNIFIED_ENABLED and settings.BAOSTOCK_DAILY_QUOTES_SYNC_ENABLED:
                _catchup_candidates.append(
                    ("baostock_daily_quotes_sync_catchup", settings.BAOSTOCK_DAILY_QUOTES_SYNC_CRON,
                     run_baostock_daily_quotes_sync, {})
                )
            if settings.BAOSTOCK_UNIFIED_ENABLED and settings.BAOSTOCK_HISTORICAL_SYNC_ENABLED:
                _catchup_candidates.append(
                    ("baostock_historical_sync_catchup", settings.BAOSTOCK_HISTORICAL_SYNC_CRON,
                     run_baostock_historical_sync, {"incremental": True})
                )
            # 🔥 basics（股票基础信息）同步：每日早晨注册（CRON 或 HH:MM 默认 06:30），
            # 但启动/重启若发生在当日 cron 时间之后会被跳过，导致当日基础信息延迟到次日拉取、
            # Dashboard 误报"基础信息过期 1 天"。故纳入启动补跑。每日任务 cron 统一为 `MM HH * * *`。
            if settings.SYNC_STOCK_BASICS_ENABLED:
                if settings.SYNC_STOCK_BASICS_CRON:
                    _basics_cron = settings.SYNC_STOCK_BASICS_CRON
                else:
                    _bhh, _bmm = (settings.SYNC_STOCK_BASICS_TIME or "06:30").split(":")
                    _basics_cron = f"{int(_bmm):02d} {int(_bhh):02d} * * *"
                _catchup_candidates.append(
                    ("basics_sync_service_catchup", _basics_cron, _run_basics_sync, {})
                )

            _catchup_jobs_added = 0

            # 🔧 bug-018 加固：启动补跑去放大。
            # 问题：后端每重启一次、只要当天已过 cron 时间就再补跑一次"全量"历史同步，
            # 反复重启就会反复全量同步（实测 43 次 catchup），造成"一遍一遍无意义地同步"。
            # 修复：补跑前先查该同步今天是否已经成功过（常规 cron 或本次补跑均可），成功则跳过。
            async def _already_synced_today(_job_ids: list[str]) -> bool:
                try:
                    from app.core.database import get_mongo_db
                    _db = get_mongo_db()
                    _today = _now.date()  # 配置时区（北京）当天，避免 UTC 序列化字符串前缀比较在凌晨误判
                    def _on_date(v):
                        _d = to_config_tz(v)
                        return _d.date() if _d else None
                    for _jid2 in _job_ids:
                        # basics 同步把记录写到 sync_status 集合（job=stock_basics_multi_source），
                        # 与写在 scheduler_executions 的其它任务不同，需分别判断。
                        if _jid2 == "basics_sync_service":
                            _hit = await _db["sync_status"].find_one(
                                {"job": "stock_basics_multi_source", "status": "success"},
                                sort=[("finished_at", -1)],
                            )
                            if _hit and _on_date(_hit.get("finished_at")) == _today:
                                return True
                            continue
                        _hit = await _db["scheduler_executions"].find_one(
                            {"job_id": _jid2, "status": "success"},
                            sort=[("timestamp", -1)],
                        )
                        if _hit and _on_date(_hit.get("timestamp")) == _today:
                            return True
                except Exception as _e2:
                    logger.warning(f"⚠️ 查询当天同步是否已成功失败 [{_job_ids}]: {_e2}")
                return False

            for _jid, _cron, _func, _kwargs in _catchup_candidates:
                try:
                    # 用 CronTrigger 反推"上一次应触发时间"：
                    # 1. next_fire 从 now 往后算下一次触发点
                    # 2. prev_fire = next_fire 往前回退一个 cron 周期
                    _trigger = cron_trigger(_cron, timezone=_tz)
                    _next_fire = _trigger.get_next_fire_time(None, _now)
                    if _next_fire is None:
                        continue
                    # 简化：如果 next_fire 的小时:分钟 == cron 的小时:分钟，且 next_fire 日期晚于今天，
                    # 说明今天的 cron 已经过去。直接解析 cron 表达式取 hour/min 比较。
                    # cron 格式：分 时 日 月 周
                    _parts = _cron.split()
                    if len(_parts) >= 2 and _parts[0].isdigit() and _parts[1].isdigit():
                        _cron_hour = int(_parts[1])
                        _cron_min = int(_parts[0])
                        # 检查今天是否是 cron 的 weekday 匹配日（cron 周字段 1-5 = 周一到周五）
                        from app.utils.trading_time import is_trading_day
                        _today_is_match = is_trading_day(_now)
                        if _today_is_match and (_now.hour > _cron_hour or (_now.hour == _cron_hour and _now.minute >= _cron_min)):
                            # 今天是 cron 生效日，且当前时间已过 cron 时间 → 判断是否已同步，未同步才补跑
                            _regular_id = _jid[:-len("_catchup")] if _jid.endswith("_catchup") else _jid
                            if await _already_synced_today([_regular_id, _jid]):
                                logger.info(
                                    f"⏭️ 启动时发现错过历史同步 cron [{_cron}]，但当天已同步成功，跳过补跑（job_id={_jid}）"
                                )
                                continue
                            _delay_sec = 30 + _catchup_jobs_added * 60
                            scheduler.add_job(
                                _func,
                                trigger="date",
                                run_date=_now + timedelta(seconds=_delay_sec),
                                id=_jid,
                                name=f"启动补跑-{_cron}",
                                kwargs=_kwargs,
                                replace_existing=True,
                                misfire_grace_time=600,
                            )
                            logger.info(
                                f"⏰ 启动时发现错过历史同步 cron [{_cron}]，"
                                f"将在 {_delay_sec}s 后补跑一次（job_id={_jid}，"
                                f"cron 时间={_cron_hour:02d}:{_cron_min:02d}，当前={_now.strftime('%H:%M')}）"
                            )
                            _catchup_jobs_added += 1
                except Exception as _e:
                    logger.warning(f"⚠️ 判断历史同步是否需要补跑失败 [{_cron}]: {_e}")

            # 🔥 当日计划快照 catchup：APScheduler 内存 job store 不补跑错过的时间点。
            # 场景：工作日 8:15 宏观快扫 / 9:00 候选池与计划快照（macro_scan_plan）若因容器
            # 在 9:00 后才启动（重启/恢复）而错过，当日宏观快照与 daily_plan_snapshots 双双
            # 缺失 → 计划生成时环境步「未就绪」、综合研判「建议买入」、作战室当日计划全部
            # 为空直到次日。修复：补跑前先确保当日宏观快照存在（缺失则先 refresh，整体
            # 有界 ~100s），再补跑候选池/计划快照。幂等：当天已有快照则跳过。
            try:
                from app.services.plan_generation_service import load_daily_plan_snapshot
                from app.utils.trading_time import is_trading_day as _is_trading_day_plan
                _plan_snap_exists = await load_daily_plan_snapshot(_now.strftime("%Y-%m-%d"))
                # 快照"有效"判定：有行业池或候选（空快照 = 宏观未就绪时的降级产物，
                # 宏观快照补齐后应重跑，不能因"存在"而跳过）
                _plan_snap_valid = bool(
                    _plan_snap_exists
                    and (
                        (_plan_snap_exists.get("industries") or _plan_snap_exists.get("candidates") or [])
                    )
                )
                if (not _plan_snap_valid) and _is_trading_day_plan(_now):
                    async def _plan_snapshot_catchup_runner():
                        """先补宏观快照（计划环境步依赖），再补当日候选池/计划快照。"""
                        try:
                            from app.services.macro import macro_service
                            existing = await macro_service.get_macro_snapshot()
                            if existing is None:
                                logger.info("🌅 [补跑] 当日宏观快照缺失，先补生成…")
                                snap = await macro_service.refresh_macro_snapshot()
                                logger.info(
                                    f"🌅 [补跑] 宏观快照补生成完成: date={snap.get('date')}, "
                                    f"方向={(snap.get('rule') or {}).get('direction')}"
                                )
                            else:
                                logger.info("🌅 [补跑] 当日宏观快照已存在，直接补计划快照")
                        except Exception as _e4:
                            logger.warning(f"⚠️ [补跑] 宏观快照补生成失败（计划将按现状执行）: {_e4}")
                        await run_macro_scan_plan()

                    _delay_plan = 30 + _catchup_jobs_added * 60 + 30
                    scheduler.add_job(
                        _plan_snapshot_catchup_runner,
                        trigger="date",
                        run_date=_now + timedelta(seconds=_delay_plan),
                        id="macro_scan_plan_catchup",
                        name="启动补跑-宏观+当日候选池与计划快照(8:15/9:00)",
                        kwargs={},
                        replace_existing=True,
                        misfire_grace_time=600,
                    )
                    logger.info(
                        f"⏰ 启动时发现当日计划快照缺失（错过 9:00 cron），"
                        f"将在 {_delay_plan}s 后先补宏观快照再补跑生成（当前={_now.strftime('%H:%M')}）"
                    )
                    _catchup_jobs_added += 1
                elif _plan_snap_valid:
                    logger.info("⏭️ 启动时发现当日计划快照已存在，跳过补跑（job_id=macro_scan_plan_catchup）")
            except Exception as _e3:
                logger.warning(f"⚠️ 当日计划快照补跑逻辑异常，跳过（不影响主流程）: {_e3}")
        except Exception as _e:
            logger.warning(f"⚠️ 启动时历史同步补跑逻辑异常，跳过（不影响主流程）: {_e}")

        # ==================== ΔG 景气度数据启动补跑 ====================
        # ΔG 为月度任务，补跑条件：dg_prosperity 集合为空 或 最近一次更新超过 35 天
        # 延迟 120s 启动，避开历史同步补跑窗口（30-90s）
        if settings.DG_PROSPERITY_SYNC_ENABLED:
            try:
                from app.core.database import get_mongo_db

                _db = get_mongo_db()
                _dg_count = await _db["dg_prosperity"].count_documents({})
                _need_catchup = False
                if _dg_count == 0:
                    _need_catchup = True
                    logger.info("📊 ΔG 数据为空，启动时将补跑刷新")
                else:
                    _latest = await _db["dg_prosperity"].find_one(
                        sort=[("updated_at", -1)]
                    )
                    if _latest and _latest.get("updated_at"):
                        try:
                            _updated_str = _latest["updated_at"]
                            # updated_at 是 ISO 格式字符串
                            from datetime import datetime as _dt
                            _updated_at = _dt.fromisoformat(_updated_str)
                            _days_since = (_now - _updated_at).days
                            if _days_since > 35:
                                _need_catchup = True
                                logger.info(
                                    f"📊 ΔG 数据已过期（最后更新: {_updated_str}，"
                                    f"距今 {_days_since} 天），启动时将补跑刷新"
                                )
                        except Exception:
                            # updated_at 格式异常，保守起见补跑
                            _need_catchup = True
                            logger.info("📊 ΔG 数据 updated_at 格式异常，启动时将补跑刷新")

                if _need_catchup:
                    scheduler.add_job(
                        run_dg_prosperity_sync,
                        trigger="date",
                        run_date=_now + timedelta(seconds=120),
                        id="dg_prosperity_sync_catchup",
                        name="启动补跑-ΔG景气度刷新",
                        replace_existing=True,
                        misfire_grace_time=600,
                    )
                    logger.info("⏰ ΔG 景气度补跑任务已安排，将在 120s 后执行")
            except Exception as _e:
                logger.warning(f"⚠️ ΔG 启动补跑逻辑异常，跳过（不影响主流程）: {_e}")

        # 确保 SchedulerService 在启动时初始化（注册事件监听器和僵尸检测）
        # 否则只有在首次调用 /api/scheduler/* 时才会创建，可能导致事件监听器永不注册
        try:
            from app.services.scheduler_service import get_scheduler_service
            svc = get_scheduler_service()
            # fix A：恢复历史停用（自动停用/手动停用）任务在调度器中的暂停状态，
            # 避免后端重启后停用状态失效被重新启用。scheduler.start() 后执行，DB 已就绪。
            try:
                await svc.restore_paused_jobs_on_startup()
            except Exception as _restore_e:
                logger.warning(f"⚠️ 恢复已停用任务暂停状态异常（忽略，不影响启动）: {_restore_e}")
            logger.info("✅ 调度器服务已初始化（事件监听器+僵尸检测已注册）")
        except Exception as e:
            logger.error(f"❌ 调度器服务初始化失败: {e}", exc_info=True)
    except Exception as e:
        logger.error(f"❌ 调度器启动失败: {e}", exc_info=True)
        raise  # 抛出异常，阻止应用启动

    try:
        yield
    finally:
        # 关闭时清理
        if scheduler:
            # 关闭前记录正在运行的任务，避免 wait=False 导致任务被静默中断
            try:
                running_jobs = scheduler.get_jobs()
                for job in running_jobs:
                    if job.next_run_time is None:
                        logger.warning(f"⚠️ 服务关闭时任务 {job.id} 仍在运行，将被中断")
            except Exception:
                pass
            try:
                scheduler.shutdown(wait=False)
                logger.info("🛑 Scheduler stopped")
            except Exception as e:
                logger.warning(f"Scheduler shutdown error: {e}")

        # 关闭 UserService MongoDB 连接
        try:
            from app.services.user_service import user_service
            user_service.close()
        except Exception as e:
            logger.warning(f"UserService cleanup error: {e}")

        await close_db()
        logger.info("TradingAgents FastAPI backend stopped")


# 创建FastAPI应用
app = FastAPI(
    title="股票分析系统 API",
    description="股票分析与批量队列系统 API",
    version=get_version(),
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
    lifespan=lifespan
)

# 安全中间件
if not settings.DEBUG:
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=settings.ALLOWED_HOSTS
    )

# CORS中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


# 操作日志中间件
app.add_middleware(OperationLogMiddleware)


# 请求日志中间件
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = time.time()

    # 跳过健康检查和静态文件请求的日志（/api/health 由容器健康检查与前端高频轮询）
    if request.url.path in ["/health", "/api/health", "/favicon.ico"] or request.url.path.startswith("/static"):
        response = await call_next(request)
        return response

    # 使用webapi logger记录请求
    logger = logging.getLogger("webapi")
    # 请求开始行降为 DEBUG：每个请求只保留一条完成日志，避免日志量翻倍
    logger.debug(f"🔄 {request.method} {request.url.path} - 开始处理")

    response = await call_next(request)
    process_time = time.time() - start_time

    # 记录请求完成
    status_emoji = "✅" if response.status_code < 400 else "❌"
    logger.info(f"{status_emoji} {request.method} {request.url.path} - 状态: {response.status_code} - 耗时: {process_time:.3f}s")

    return response


# 全局异常处理
# 请求ID/Trace-ID 中间件（需作为最外层，放在函数式中间件之后）
from app.middleware.request_id import RequestIDMiddleware

app.add_middleware(RequestIDMiddleware)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logging.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "data": None,
            "message": "服务器内部错误，请稍后重试",
            "code": 500,
            "request_id": getattr(request.state, "request_id", None)
        }
    )


# 测试端点 - 验证中间件是否工作
@app.get("/api/test-log")
async def test_log():
    """测试日志中间件是否工作"""
    logging.getLogger("webapi").info("🧪 测试端点被调用")
    return {"message": "测试成功", "timestamp": time.time()}

# 注册路由
app.include_router(health.router, prefix="/api", tags=["health"])
app.include_router(data_status.router, tags=["data-status"])
app.include_router(auth.router, prefix="/api/auth", tags=["authentication"])
app.include_router(analysis.router, prefix="/api/analysis", tags=["analysis"])
app.include_router(reports.router, tags=["reports"])
app.include_router(screening.router, prefix="/api/screening", tags=["screening"])
# 候选池（行业→个股→择时 流水线）
from app.routers import candidate as candidate_router

app.include_router(candidate_router.router, prefix="/api", tags=["candidate"])
app.include_router(queue.router, prefix="/api/queue", tags=["queue"])
app.include_router(favorites.router, prefix="/api", tags=["favorites"])
app.include_router(stocks_router.router, prefix="/api", tags=["stocks"])
app.include_router(multi_market_stocks_router.router, prefix="/api", tags=["multi-market"])
app.include_router(stock_data_router.router, tags=["stock-data"])
app.include_router(stock_sync_router.router, tags=["stock-sync"])
app.include_router(tags.router, prefix="/api", tags=["tags"])
app.include_router(config.router, prefix="/api", tags=["config"])
app.include_router(model_capabilities.router, tags=["model-capabilities"])
app.include_router(usage_statistics.router, tags=["usage-statistics"])
app.include_router(database.router, prefix="/api/system", tags=["database"])
app.include_router(cache.router, tags=["cache"])
app.include_router(operation_logs.router, prefix="/api/system", tags=["operation_logs"])
app.include_router(logs.router, prefix="/api/system", tags=["logs"])
app.include_router(portfolio.router, prefix="/api/portfolio", tags=["portfolio"])
app.include_router(retail.router, prefix="/api/retail", tags=["retail"])
# 个股预警
from app.routers import stock_alerts as stock_alerts_router

app.include_router(stock_alerts_router.router, prefix="/api/stock", tags=["stock-alerts"])
# 监控中心
from app.routers import monitor as monitor_router

app.include_router(monitor_router.router, tags=["monitor"])
# 新增：系统配置只读摘要
from app.routers import system_config as system_config_router

app.include_router(system_config_router.router, prefix="/api/system", tags=["system"])

# 通知模块（REST + SSE）
app.include_router(notifications_router.router, prefix="/api", tags=["notifications"])

# 🔥 WebSocket 通知模块（替代 SSE + Redis PubSub）
app.include_router(websocket_notifications_router.router, prefix="/api", tags=["websocket"])

# 定时任务管理
app.include_router(scheduler_router.router, tags=["scheduler"])

app.include_router(sse.router, prefix="/api/stream", tags=["streaming"])
app.include_router(sync_router.router)
app.include_router(multi_source_sync.router)
app.include_router(paper_router.router, prefix="/api", tags=["paper"])
app.include_router(tushare_init.router, tags=["tushare-init"])
app.include_router(akshare_init.router, tags=["akshare-init"])
app.include_router(baostock_init.router, tags=["baostock-init"])
app.include_router(historical_data.router, tags=["historical-data"])
app.include_router(multi_period_sync.router, tags=["multi-period-sync"])
app.include_router(financial_data.router, tags=["financial-data"])
app.include_router(news_data.router, tags=["news-data"])
# 社媒舆情和内部消息路由
app.include_router(social_media.router, tags=["social-media"])
app.include_router(internal_messages.router, tags=["internal-messages"])
app.include_router(vibe_router.router, tags=["vibe-research"])

# 研报雷达（资讯雷达下方新增：研报价值榜 + 详情 + 刷新）
from app.routers import research_radar as research_radar_router

app.include_router(research_radar_router.router, tags=["research-radar"])
# 宏观快扫（盘前）路由
from app.routers import macro as macro_router

app.include_router(macro_router.router, tags=["macro"])

from app.routers import signal_tracking as signal_tracking_router

app.include_router(signal_tracking_router.router, tags=["signal-tracking"])

from app.routers import plans as plans_router

app.include_router(plans_router.router, tags=["plans"])
# 周度复盘（P3）
from app.routers import weekly_review as weekly_review_router

app.include_router(weekly_review_router.router, tags=["weekly-review"])
# 作战室聚合（P4）
from app.routers import war_room as war_room_router

app.include_router(war_room_router.router, tags=["war-room"])
# 策略系统（筛选 + 回测）
from app.routers import strategy as strategy_router

app.include_router(strategy_router.router, tags=["strategy"])

# 交易驾驶舱（左侧观察 · 右侧确认 · 纪律离场）
from app.routers import cockpit as cockpit_router

app.include_router(cockpit_router.router, tags=["cockpit"])

# 今日待办（买 / 盯 / 卖 一个页面）
from app.routers import today as today_router

app.include_router(today_router.router, tags=["today"])


@app.get("/")
async def root():
    """根路径，返回API信息"""
    logging.getLogger("webapi").info("🏠 根路径被访问")
    return {
        "name": "股票分析系统 API",
        "version": get_version(),
        "status": "running",
        "docs_url": "/docs" if settings.DEBUG else None
    }


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level="info",
        reload_dirs=["app"] if settings.DEBUG else None,
        reload_excludes=[
            "__pycache__",
            "*.pyc",
            "*.pyo",
            "*.pyd",
            ".git",
            ".pytest_cache",
            "*.log",
            "*.tmp"
        ] if settings.DEBUG else None,
        reload_includes=["*.py"] if settings.DEBUG else None
    )