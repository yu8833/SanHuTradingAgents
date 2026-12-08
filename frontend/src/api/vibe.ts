import { ApiClient } from './request'

// ---------------------------------------------------------------------------
// API 缓存（保证数据及时的前提下减少重复请求）
// ---------------------------------------------------------------------------

interface CacheEntry {
  data: any
  expire: number
}

const apiCache = new Map<string, CacheEntry>()
const MAX_CACHE_SIZE = 100

function getCacheKey(url: string, params?: Record<string, any>): string {
  if (!params) return url
  const sortedParams = Object.keys(params).sort().map(k => `${k}=${params[k]}`).join('&')
  return `${url}?${sortedParams}`
}

async function cachedGet<T>(
  url: string,
  params?: Record<string, any>,
  ttl: number = 60000,
  config?: Record<string, any>
): Promise<T> {
  const key = getCacheKey(url, params)
  const hit = apiCache.get(key)
  
  if (hit && hit.expire > Date.now()) {
    return hit.data as T
  }
  
  const result = params
    ? await ApiClient.get<T>(url, params, config)
    : await ApiClient.get<T>(url, undefined, config)
  
  apiCache.set(key, { data: result, expire: Date.now() + ttl })
  
  if (apiCache.size > MAX_CACHE_SIZE) {
    const oldestKey = Array.from(apiCache.keys()).sort(
      (a, b) => apiCache.get(a)!.expire - apiCache.get(b)!.expire
    )[0]
    apiCache.delete(oldestKey)
  }
  
  return result as unknown as T
}

function clearCache(pattern?: string) {
  if (!pattern) {
    apiCache.clear()
    return
  }
  for (const key of apiCache.keys()) {
    if (key.includes(pattern)) {
      apiCache.delete(key)
    }
  }
}

// ---------------------------------------------------------------------------
// 类型定义
// ---------------------------------------------------------------------------

export interface IndexQuote {
  name: string
  price: number
  change_pct: number
  change_amt: number
}

export interface GlobalIndex {
  key: string
  name: string
  region: string
  price: number | null
  change_pct: number | null
}

export interface GlobalStock {
  query: string
  name: string
  region: string
  price: number | null
  change_pct: number | null
}

export interface MarketSentiment {
  up: number
  down: number
  flat: number
  zt: number
  zt_real: number
  dt: number
  dt_real: number
  active: string
  breadth: string
  speculation: string
  date: string
}

export interface SectorFlow {
  name: string
  pct: number
  net: number
  inflow: number
  outflow: number
  firms: number
  ths_code?: string
  /** 行业指数点位 */
  index?: number
  /** 领涨股名称 */
  lead?: string
  /** 领涨股涨跌幅 % */
  lead_pct?: number
  /** 领涨股当前价 元 */
  lead_price?: number
}

export interface IndustryPeriodRow {
  name: string
  pct: number
  net: number
  inflow: number
  outflow: number
  firms: number
}

export interface IndustryPeriodFlows {
  as_of: string
  updated_at?: string
  /** key: '3' | '5' | '10' | '20' */
  periods: Record<string, IndustryPeriodRow[]>
}

export interface MarketOverview {
  sentiment: MarketSentiment
  sectors: SectorFlow[]
  updated: string
}

// ---------------------------------------------------------------------------
// 市场看板（借鉴 tickflow Dashboard）
// ---------------------------------------------------------------------------

export interface RadarDim {
  key: string
  label: string
  value: number
}

export interface MarketRankItem {
  name: string
  pct: number
  net: number
  etf_name?: string
}

export interface MarketTopRow {
  code: string
  name: string
  close: number
  pct_chg: number
  amount: number
  turnover_rate: number
}

export interface DashboardLimit {
  limit_up: number
  limit_down: number
  seal_rate: number | null
  max_boards: number
  tiers: { boards: number; count: number; plus?: boolean }[]
  /** 涨跌分布两端口径：eastmoney_pool=东财封板池（与短线情绪一致）；threshold=涨跌幅阈值近似 */
  source?: 'eastmoney_pool' | 'threshold'
  zt_band?: number
  dt_band?: number
}

export interface MarketRegime {
  trend: 'bull' | 'bear' | 'sideways'
  trend_label: string
  volatility: 'high' | 'low' | 'unknown' | null
  volatility_label: string
  advice: string
  as_of?: string | null
}

export interface MarketDashboard {
  as_of: string
  trade_date?: string
  regime?: MarketRegime | null
  indices: IndexQuote[]
  breadth: {
    total: number
    up: number
    down: number
    flat: number
    up_pct: number
    down_pct: number
    avg_pct: number
    median_pct: number
    strong_up: number
    strong_down: number
  }
  amount: { total: number; avg: number }
  distribution: { label: string; count: number; pct: number; dir: -1 | 0 | 1 }[]
  limit: DashboardLimit
  activity: { avg_turnover: number; high_turnover: number; high_turnover_pct: number }
  radar: RadarDim[]
  emotion: { score: number; label: string }
  top_gainers: MarketTopRow[]
  top_losers: MarketTopRow[]
  turnover_leaders: MarketTopRow[]
  active_leaders: MarketTopRow[]
  industry_rank: { leading: MarketRankItem[]; lagging: MarketRankItem[]; as_of?: string }
  updated: string
}

export interface PreOpenBand {
  key: string
  label: string
  tone: 'up' | 'down' | 'flat'
  lo: number | null
  hi: number | null
}

export interface PreOpenOverseas {
  key: string
  name: string
  price: number | null
  change_pct: number | null
}

export interface PreOpenStructure {
  date: string
  zt: number
  zt_delta: number | null
  max_boards: number
  max_boards_delta: number | null
  lianban: number
  lianban_delta: number | null
  seal_rate: number | null
  seal_delta_pt: number | null
}

export interface PreOpen {
  as_of: string
  bands: PreOpenBand[]
  gap: {
    pct: number | null
    band: string | null
    label: string
    tone: 'up' | 'down' | 'flat'
    basis_name: string
    degraded: boolean
  }
  overseas: PreOpenOverseas[]
  structure: PreOpenStructure | null
  note?: string
}

export interface MarketEvent {
  id: string
  /** 规则键（用于前几日事件去重） */
  key?: string
  /** 事件发布日 */
  day?: string
  /** 距今天数，0 表示今日 */
  age?: number
  /** 影响延续窗口（自然日） */
  carry?: number
  /** 影响仍在持续时的说明文案 */
  persist_note?: string
  time: string
  datetime: string
  title: string
  region: 'CN' | 'US' | 'EU' | string
  /** ongoing = 已公布且影响窗口未结束，仍按当前影响计入判断 */
  status: 'pending' | 'released' | 'ongoing' | 'expired'
  forecast?: number | null
  actual?: number | null
  prev?: number | null
  surprise_label?: string
  direction: 'bull' | 'bear' | 'neutral'
  impact: 'none' | 'volatility' | 'direction'
  strength?: '轻' | '中' | '重' | string
  horizon?: string
  action?: string
  sectors?: string[]
  transmission?: string[]
  watch?: string
  /** 已公布事件的新闻检索入口（后端按标题+日期生成） */
  url?: string
  score?: number | null
}

export interface MarketEvents {
  date: string
  updated: string
  events: MarketEvent[]
  source_ok: boolean
  source?: string
}

export interface MarketPositionMetric {
  key: string
  /** 指标分组：估值 / 位置 / 情绪 / 参与度 / 底部特征 */
  group: string
  label: string
  unit: string
  value: number | null
  percentile: number | null
  window_years: number
  samples: number
  /** 数值越高越热（长期分位用于热度换算）；false 表示越高越冷 */
  higher_is_hot: boolean
  /** 是否参与合成分位 */
  in_composite: boolean
  /** 近 1 年分位（与 10 年分位对照，识别长期漂移；样本不足为 null） */
  percentile_1y?: number | null
  /** 当前值实际所属交易日（实时行 = 今天；估值取 daily_basic，可能早一天） */
  as_of?: string
  /** 当前值是否来自当日实时快照 */
  live?: boolean
  /** 盘中按交易进度折算后的全天口径值（仅成交额；分位用它计算） */
  projected_value?: number | null
  /** 交易进度（0~1，仅盘中成交额） */
  progress?: number
  desc: string
}

export interface MarketPositionBin {
  key: string
  label: string
  lo: number
  hi: number
  n: number
  median_return: number | null
  win_rate: number | null
}

export interface MarketPositionZoneStat {
  label: string
  n: number
  median_return: number | null
  win_rate: number | null
}

export interface MarketPositionGuide {
  key: string
  title: string
  rule: string
  stats: string
  /** 触发阈值：逃顶为 80（≥），判底为 20（≤） */
  threshold?: number
  active: boolean
  advice: string
}

export interface MarketPositionPoint {
  date: string
  pct: number
}

export interface MarketPositionAnalogCase {
  date: string
  composite: number | null
  forward_return: number | null
  similarity: number
}

export interface MarketPositionAnalogs {
  metric: string
  day: number
  n: number
  median_return: number | null
  win_rate: number | null
  cases: MarketPositionAnalogCase[]
  note: string
}

/** 与当前合成分位同档（±2）的历史时点，供主图橙点与行业榜联动 */
export interface MarketPositionSameLevel {
  date: string
  pct: number
  fwd20: number | null
}

/** 同分位时点行业榜行：行业等权指数涨跌幅 + 上涨占比 + 成分家数 */
export interface PositionIndustryRow {
  industry: string
  /** 行业指数涨跌幅 %（等权行业指数口径） */
  pct: number
  /** 行业成分上涨占比 %，fwd20 模式为 null */
  up_pct: number | null
  /** 成分股家数 */
  n: number
}

export interface PositionIndustryAt {
  ready: boolean
  date: string
  mode: 'day' | 'fwd20' | string
  up: PositionIndustryRow[]
  down: PositionIndustryRow[]
  /** fwd20 模式：20 日窗口结束日 */
  end?: string
  /** fwd20 模式：实际交易日数 */
  days?: number
  note?: string
}

export interface MarketPosition {
  ready: boolean
  as_of: string
  /** 最后一行是否来自当日实时快照（盘中）；false 为收盘后固化的完整日线 */
  live?: boolean
  /** 历史基线最后一个完整交易日（实时行的分位参照） */
  baseline_as_of?: string
  /** 盘中成交额折算后的全天口径值 */
  amount_projected?: number | null
  /** 当日交易进度（0~1） */
  progress?: number
  updated: string
  window_years: number
  /** 近 10 年窗口真实起止日期（前端标题用「近 10 年 · start ~ end」） */
  window?: { start: string; end: string; years: number }
  samples: number
  /** 与当前合成分位同档（±2）的历史时点，主图橙点 + 行业榜联动 */
  same_level?: MarketPositionSameLevel[]
  position: MarketPositionMetric[]
  composite: {
    percentile: number | null
    label: string
    zone: 'overheated' | 'warm' | 'neutral' | 'cool' | 'oversold' | 'unknown' | string
    advice: string
    components: string[]
    /** 合成维度：深度 / 情绪 / 参与度，维度间等权 */
    dimensions?: { key: string; label: string; weight: number; components: string[]; value: number | null }[]
    /** 分位窗口内合成分位曲线（最多 180 个点，另保留同分位时点） */
    series: MarketPositionPoint[]
    /** 五档阈值：按合成自身分布定标的分位（P80 / P60 / P40 / P20） */
    thresholds: { top: number; warm: number; cool: number; bottom: number }
  }
  forward: {
    day: number
    samples: number
    window_years: number
    bins: MarketPositionBin[]
    current_bin: string | null
    current_percentile: number | null
    zones: { hot: MarketPositionZoneStat; cold: MarketPositionZoneStat }
  } | null
  /** 逃顶 / 判断底部的判据与历史证据 */
  guidance: {
    top: MarketPositionGuide
    bottom: MarketPositionGuide
    current: { zone: string; label: string; percentile: number | null; advice: string }
  } | null
  analogs: MarketPositionAnalogs | null
  divergence: { level: 'danger' | 'warning' | 'info' | string; title: string; detail: string }[]
  note: string
}

// 大盘增强指标：温度分位 / 宽度曲线 / 风格轮动 / 成交额集中度 / 盘中预警
export interface MarketTemperatureItem {
  key: string
  label: string
  unit: string
  value: number
  rank: number | null
  median: number | null
  samples: number
  higher_is_hot: boolean
  desc: string
  /** 盘中累计型指标（成交额/换手）按交易进度折算后的全天等效值，仅用于分位比较 */
  projected?: number
}

export interface MarketBreadthPoint {
  date: string
  adl: number
  up_pct: number
  ma20_above: number | null
  zt: number
}

export interface MarketMetrics {
  ready: boolean
  as_of: string
  is_live: boolean
  /** 交易时段状态：pre_market / morning_session / noon_break / afternoon_session / after_market / closed */
  status?: string
  /** 状态中文：盘前 / 盘中 / 午间休市 / 已收盘 / 休市 */
  status_label?: string
  finalized?: boolean
  updated: string
  temperature: MarketTemperatureItem[]
  breadth: {
    series: MarketBreadthPoint[]
    ma20_above: number | null
    zt: number
    dt: number
  }
  style: {
    as_of: string
    mv_as_of?: string
    buckets: { key: string; label: string; pct: number; share: number; count: number }[]
    spread: number
  } | null
  concentration: {
    as_of: string
    total: number
    top1_share: number
    top10_share: number
    hhi: number
    count: number
  } | null
  alerts: { level: 'danger' | 'warning' | 'info'; title: string; detail: string }[]
  note: string
}

export interface LianbanStock {
  code: string
  name: string
  boards: number
  price: number
  pct: number
  amount: number | null
  float_cap: number | null
  industry: string
}

export interface EmotionPoolRow {
  code: string
  name: string
  price: number
  pct: number
  amount: number | null
  industry: string
  /** 连板数（涨停池） */
  boards?: number
  /** 炸板次数（炸板池） */
  break_times?: number
  /** 连续跌停天数（跌停池） */
  days?: number
}

export interface EmotionPools {
  zt: EmotionPoolRow[]
  zb: EmotionPoolRow[]
  dt: EmotionPoolRow[]
  /** 昨涨停池（晋级阶梯分母口径） */
  yzt?: EmotionPoolRow[]
}

export interface ShortTermEmotion {
  date: string
  updated?: string
  zt_count: number
  dt_count: number
  zt_real: number
  dt_real: number
  zb_count: number
  max_boards: number
  lianban_count: number
  ladder: { boards: number; count: number; plus: boolean }[]
  lianban_stocks: LianbanStock[]
  pools?: EmotionPools
  seal_rate: number | null
  break_rate: number | null
  promotion_rate: number | null
  yzt_count: number
}

export interface EmotionHistoryPoint {
  date: string
  zt: number
  zb: number
  dt: number
  max_boards: number
  lianban: number
  seal_rate: number | null
}

export interface EmotionHistory {
  days: number
  series: EmotionHistoryPoint[]
  updated?: string
}

export interface TurnoverStock {
  code: string
  name: string
  price: number | null
  pct: number | null
  amount: number
  mcap: number
  industry: string
}

export interface TurnoverTop {
  stocks: TurnoverStock[]
  updated: string
}

export interface ConceptItem {
  code: string
  name: string
  pct_chg: number
  lead_code: string
  lead_name: string
  money_flow: number
  turnover: number
}

export interface ConceptAnalysis {
  total: number
  as_of: string
  breadth: { up: number; down: number; avg_pct: number }
  concepts: ConceptItem[]
  gainers: ConceptItem[]
  losers: ConceptItem[]
  money_leaders: ConceptItem[]
  money_followers: ConceptItem[]
}

// ── 个股分析 · 六图四象限 + 30 日时间轴 ──
// frames[date][code] → 8 元组：[pct 涨跌幅%, amt 成交额亿, turn 换手%, pe 市盈率,
//                              mv 总市值亿, main 主力净流入亿, board 连板高度, d5 5日涨跌%]
export const SQ = { P: 0, AMT: 1, TURN: 2, PE: 3, MV: 4, MAIN: 5, BOARD: 6, D5: 7 } as const
export type SQKey = keyof typeof SQ

export interface StockQuadrant {
  total: number
  as_of: string
  breadth: { up: number; down: number; avg_pct: number }
  dates: string[]
  meta: Record<string, { name: string; industry: string }>
  frames: Record<string, Record<string, number[]>>
}

// 轻量首屏：dates + meta + 最新一帧（历史帧按需加载）
export interface StockQuadrantSlim {
  total: number
  as_of: string
  breadth: { up: number; down: number; avg_pct: number }
  dates: string[]
  meta: Record<string, { name: string; industry: string }>
  frame: Record<string, number[]>
}

// 板块象限（趋势分析 · 概念/行业）：仅当前快照帧 + 跳转链接
export interface BoardQuadrant {
  total: number
  as_of: string
  updated_at?: string
  breadth: { up: number; down: number; avg_pct: number }
  meta: Record<string, { name: string; industry: string; link: string }>
  frame: Record<string, number[]>
}

export interface StockQuote {
  code: string
  name: string
  price: number | null
  change_pct: number | null
  change_amt: number | null
  pe_ttm: number | null
  pb: number | null
  mcap_yi: number | null
  float_mcap_yi: number | null
  amount_wan: number | null
  turnover_pct: number | null
}

export interface RadarItem {
  title: string
  url: string
  time: string
  source: string
  summary?: string
  zh?: string
  ts?: number
}

export interface Industry {
  key: string
  name: string
  accent: string
  total: number
  items: RadarItem[]
}

export interface RadarData {
  generated_at: string | null
  recent_days: number
  industries: Industry[]
  stats: {
    industries: number
    total_sources: number
    failed_sources?: number
  }
}

// ---------------------------------------------------------------------------
// 研报雷达
// ---------------------------------------------------------------------------

export interface ResearchReportItem {
  info_code: string
  title: string
  stock_code: string
  stock_name: string
  industry: string
  org: string
  analysts: string[]
  publish_date: string
  rating: string | null
  rating_prev: string | null
  rating_change: 'first' | 'upgrade' | 'maintain' | 'downgrade' | 'unknown'
  target_price: number | null
  current_price: number | null
  upside_pct: number | null
  eps_forecast: { y1: number | null; y2: number | null; y3: number | null }
  eps_period?: string | null
  pages: number | null
  score: number | null
  grade: 'S' | 'A' | 'B' | 'C' | null
  source?: 'eastmoney' | 'tushare'
  factors?: Record<string, number>
  reasons: string[]
  pdf_url: string
}

export interface ResearchRadarKpis {
  total: number
  listed: number
  observation?: number
  with_target: number
  first_coverage: number
  hot_industry: string
}

export interface ResearchRadarData {
  generated_at: string
  cached: boolean
  degraded?: boolean
  window_days: number
  source_status: { eastmoney: string; tushare: string }
  kpis: ResearchRadarKpis
  facets?: { industries: { name: string; count: number }[] }
  items: ResearchReportItem[]
}

export interface ResearchRadarParams {
  scope?: 'stock' | 'industry' | 'macro'
  window?: number
  industry?: string
  tag?: string
  limit?: number
}

export type BottleneckLevel = 'high' | 'mid' | 'low'

export interface SectorLink {
  name: string
  role: string
  focus: string
  bottleneck: BottleneckLevel
}

export interface SectorLayer {
  name: string
  desc: string
  nodes: SectorLink[]
}

export interface BottleneckDimension {
  dimension: string
  items: string[]
}

export interface SectorNode {
  key: string
  label: string
  tagline: string
  hot: boolean
  verified: boolean
  nodes: string[]
  // 扩展字段（仅 verified=true 的板块使用）
  summary?: string
  layers?: SectorLayer[]
  bottlenecks?: BottleneckDimension[]
}

export interface SectorsData {
  sectors: SectorNode[]
}

export interface Note {
  id: string
  kind: string
  title: string
  content: string
  ts: number
}

export interface Announcement {
  date: string
  title: string
  type: string
  url: string
}

export interface NewsItem {
  title: string
  url: string
  publish_time: string
  source: string
  content?: string
  symbol?: string
  stock_codes?: string[]
}

// ---------------------------------------------------------------------------
// 市场综合研判（纯 LLM 综合研判：四页内容 + 买卖清单）
// ---------------------------------------------------------------------------

export interface SynthesisVerdict {
  direction: string       // 大盘方向结论
  confidence: number | null // 置信度 0-100
  conclusion: string      // 综合研判结论
  status?: string         // 现状：今日市场整体表现
  reasons?: string[]      // 引起现状的原因
  operation_points?: {    // 操作要点（必填结构）
    main_direction?: string        // 主攻方向
    avoid_direction?: string       // 回避方向
    position_discipline?: string   // 仓位纪律
  }
  external_observation?: string  // 外围（美股/大宗商品）对A股情绪的传导路径
  strategy: string        // 当下建议策略
  watch?: string[]        // 今日需盯的观察信号
  risk_tips: string[]     // 风险提示
  extra?: string[]        // AI 自主补充的其他重要内容
}

export interface SynthesisSourceRef {
  type?: string
  ref?: string
  label?: string
}

export interface SynthesisBuyItem {
  code: string
  name?: string
  trigger_price?: number | null
  last_price?: number | null
  distance_pct?: number | null
  triggered?: boolean
  confirmed?: boolean
  signal_label?: string
  source?: SynthesisSourceRef | null
  plan_id?: string | null
  advice?: string
  buy_reason?: string
  reasons?: { kind: string; text: string }[]
}

export interface SynthesisSellItem {
  code: string
  name?: string
  quantity?: number
  avg_cost?: number
  last_price?: number | null
  profit_loss_rate?: number | null
  stop_loss_price?: number | null
  take_profit_price?: number | null
  advice?: string
  advice_label?: string
  advice_text?: string
  sell_pct?: number
  reason?: string | null
  holding?: boolean
  reasons?: { kind: string; text: string }[]
}

export interface SynthesisSources {
  dashboard?: MarketDashboard | null
  emotion?: ShortTermEmotion | null
  concept?: ConceptAnalysis | null
  regime?: any | null
  radar?: RadarData | null
}

export interface MarketSynthesis {
  verdict: SynthesisVerdict | null
  buys: SynthesisBuyItem[]
  sells: SynthesisSellItem[]
  buy_count: number
  sell_count: number
  llm_available: boolean
  as_of: string
  trade_date?: string
  sources: SynthesisSources | null
}

// ---------------------------------------------------------------------------
// 本地存储（研究记录）
// ---------------------------------------------------------------------------

const NOTES_KEY = 'vibe_research_notes'
const MAX_NOTES = 200

const WATCHLIST_KEY = 'vibe_watchlist'
const MAX_WATCHLIST = 20

// ---------------------------------------------------------------------------
// API 接口
// ---------------------------------------------------------------------------

export const vibeApi = {
  // 复盘模块
  async getIndices() {
    return cachedGet<IndexQuote[]>('/api/vibe/indices', undefined, 30000)
  },

  async getGlobalIndices() {
    return cachedGet<GlobalIndex[]>('/api/vibe/global-indices', undefined, 600000)
  },

  async getGlobalStocks() {
    return cachedGet<GlobalStock[]>('/api/vibe/global-stocks', undefined, 600000)
  },

  async getMarketOverview(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/overview')
    return cachedGet<MarketOverview>('/api/vibe/market/overview', undefined, 180000, { timeout: 15000 })
  },

  async getDashboard(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/dashboard')
    // 冷启动需重算 regime（约 30s+），超时设 45s，避免整块市场状态被判失败后静默消失
    return cachedGet<MarketDashboard>('/api/vibe/market/dashboard', undefined, 180000, { timeout: 45000 })
  },

  // 今日宏观事件：白名单过滤 + 影响分档（none / volatility / direction），5 分钟前端缓存
  async getMarketEvents(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/events')
    return cachedGet<MarketEvents>('/api/vibe/market/events', undefined, 300000, { timeout: 25000 })
  },

  // 大盘增强指标：盘中实时点 + 历史分位（后端交易时段缓存 120s）
  async getMarketMetrics(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/metrics')
    return cachedGet<MarketMetrics>('/api/vibe/market/metrics', undefined, 120000, { timeout: 20000 })
  },

  // 开盘情景：隔夜外盘（A50/美股期货/商品）+ 上一交易日情绪结构，短缓存 5 分钟
  async getPreOpen(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/pre-open')
    return cachedGet<PreOpen>('/api/vibe/market/pre-open', undefined, 120000, { timeout: 30000 })
  },

  // 大盘位置：近 10 年历史分位 / 历史分位映射未来收益 / 背离（后端首次构建中会返回 ready=false）
  async getMarketPosition(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/position')
    const res = await ApiClient.get<any>('/api/vibe/market/position', undefined, { timeout: 40000 })
    return (res?.data || { ready: false, position: [], divergence: [] }) as MarketPosition
  },

  // 同分位时点行业榜：某交易日「当日 / 其后20日」行业涨跌 Top5（基线构建中返回 ready=false）
  async getPositionIndustryAt(date: string, mode: 'day' | 'fwd20' = 'day'): Promise<PositionIndustryAt> {
    const res = await ApiClient.get<any>(
      '/api/vibe/market/position/industry-at',
      { date, mode },
      { timeout: 30000 }
    )
    return (res?.data || { ready: false, date, mode, up: [], down: [] }) as PositionIndustryAt
  },

  async getEmotion(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/emotion')
    return cachedGet<ShortTermEmotion>('/api/vibe/market/emotion', undefined, 180000, { timeout: 15000 })
  },

  // 短线情绪 · 近 10 交易日序列（后端长缓存 1 小时；首屏不阻塞主情绪接口）
  async getEmotionHistory(days = 10, refresh = false) {
    if (refresh) clearCache('/api/vibe/market/emotion/history')
    return cachedGet<EmotionHistory>(
      '/api/vibe/market/emotion/history', { days }, 1800000, { timeout: 30000 }
    )
  },

  // 最新交易日（权威交易日历轻量接口）：页面标题首屏即显示正确交易日，避免先显示当天再纠正
  async getLatestTradeDate(): Promise<string> {
    try {
      const res = await ApiClient.get<any>('/api/vibe/market/trade-date', undefined, { timeout: 8000 })
      return (res?.data?.trade_date as string) || ''
    } catch (e: any) {
      console.warn('[getLatestTradeDate] 获取最新交易日失败:', e?.message || e)
      return ''
    }
  },

  async getTurnoverTop() {
    return cachedGet<TurnoverTop>('/api/vibe/market/turnover-top', undefined, 180000, { timeout: 15000 })
  },

  async getStockQuadrant() {
    // 冷启动构建含 30 帧全市场聚合，可能达 40s+；预热后命中缓存即秒级，超时给足兜底
    return cachedGet<StockQuadrant>('/api/vibe/market/stock-quadrant', undefined, 120000, { timeout: 90000 })
  },

  async getStockQuadrantSlim(refresh = false) {
    // 首屏轻量：仅最新帧 + meta + dates（约 150KB gzip），弱网秒开；历史帧走 day 接口按需
    // 冷构建实测约 22s（缓存命中毫秒级），20s 会稳定误判超时导致个股趋势多张图空白，故与全局超时对齐到 60s
    if (refresh) clearCache('/api/vibe/market/stock-quadrant/slim')
    return cachedGet<StockQuadrantSlim>('/api/vibe/market/stock-quadrant/slim', undefined, 120000, { timeout: 60000 })
  },

  async getStockQuadrantDay(date: string) {
    return ApiClient.get<{ date: string; frame: Record<string, number[]> }>(
      '/api/vibe/market/stock-quadrant/day', { date }, { timeout: 20000 }
    )
  },

  // 个股趋势 · 单股AI操作结论（基于个股趋势帧数据，规则引擎实时生成，不做前端缓存）
  async getStockQuadrantAiAnalysis(code: string) {
    return ApiClient.get<any>(
      '/api/vibe/market/stock-quadrant/ai-analysis', { code }, { timeout: 60000 }
    )
  },

  // 股票筛选 · 候选股维度一致性 AI 分析（趋势象限/择时/ΔG/预警 四维共振或背离解读）
  async getStockQuadrantAiConsistency(payload: {
    code: string
    name?: string
    industry?: string
    signal_type?: string
    signal_label?: string
    dg_quadrant?: string
    aux_warnings?: string[]
  }) {
    return ApiClient.post<any>(
      '/api/vibe/market/stock-quadrant/ai-consistency', payload, { timeout: 60000 }
    )
  },

  // 板块象限（趋势分析）：概念当前帧（仅最新快照，轻量，秒回；行业趋势走 IndustryPanorama）
  async getBoardQuadrant(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/board-quadrant')
    return cachedGet<BoardQuadrant>(
      '/api/vibe/market/board-quadrant', undefined, 180000, { timeout: 20000 }
    )
  },

  // 大盘看板 · 行业多周期资金流（同花顺 3/5/10/20 日排行，market 级缓存）
  async getIndustryPeriodFlows(refresh = false) {
    if (refresh) clearCache('/api/vibe/market/industry-period-flows')
    return cachedGet<IndustryPeriodFlows>(
      '/api/vibe/market/industry-period-flows', undefined, 180000, { timeout: 20000 }
    )
  },

  // 大盘看板 · 行业 AI 分析（LLM 优先，规则兜底，不做前端缓存）
  async getIndustryAiAnalysis(name: string) {
    return ApiClient.get<any>(
      '/api/vibe/market/industry-ai-analysis', { name }, { timeout: 60000 }
    )
  },

  // 资讯模块
  async getRadar() {
    return cachedGet<RadarData>('/api/vibe/radar', undefined, 3600000)
  },

  // 市场综合研判（verdict 市场级缓存秒开；refresh=true 强制重新研判）
  async getSynthesis(refresh = false) {
    const params = refresh ? { refresh: 1 } : undefined
    const res = await ApiClient.get<any>('/api/vibe/market/synthesis', params, { timeout: 180000 })
    return res.data as MarketSynthesis
  },

  async refreshRadar() {
    clearCache('/api/vibe/radar')
    return ApiClient.post<RadarData>('/api/vibe/radar/refresh')
  },

  // 研报雷达：价值榜（按 scope 分个股/行业/宏观）
  async getResearchRadar(params: ResearchRadarParams = {}) {
    return cachedGet<ResearchRadarData>(
      '/api/vibe/research-radar', params as Record<string, any>, 600000, { timeout: 60000 }
    )
  },

  // 研报雷达：详情（东财字段 + Tushare 指标 + 同花顺一致预期）
  async getResearchReportDetail(info_code: string, code: string, date = '', org = '') {
    return ApiClient.get<any>(
      '/api/vibe/research-radar/detail', { info_code, code, date, org }, { timeout: 30000 }
    )
  },

  // 研报雷达：强制刷新（需登录；后端 5 分钟防抖）
  async refreshResearchRadar(scope: 'stock' | 'industry' | 'macro' = 'stock') {
    clearCache('/api/vibe/research-radar')
    return ApiClient.post<ResearchRadarData>(
      '/api/vibe/research-radar/refresh', undefined, { params: { scope }, timeout: 120000 }
    )
  },

  async getAnnouncements(code: string, limit = 15) {
    return ApiClient.get<Announcement[]>(`/api/vibe/announcements?code=${code}&limit=${limit}`)
  },

  async getNews(code: string, limit = 20) {
    return ApiClient.get<NewsItem[]>(`/api/vibe/news?code=${code}&limit=${limit}`)
  },

  async getNewsBatch(codes: string[], limit = 10) {
    if (codes.length === 0) return { success: true, data: [] as (NewsItem & { stock_codes: string[] })[], message: '' }
    const key = getCacheKey('/api/vibe/news/batch', { codes: codes.join(','), limit })
    const cached = apiCache.get(key)
    let since = ''
    if (cached && cached.data?.data?.length > 0) {
      const items = cached.data.data as (NewsItem & { stock_codes: string[] })[]
      since = items[0]?.publish_time || ''
    }
    const result = since
      ? await ApiClient.get<(NewsItem & { stock_codes: string[] })[]>(
          `/api/vibe/news/batch?codes=${codes.join(',')}&limit=${limit}&since=${encodeURIComponent(since)}`
        )
      : await ApiClient.get<(NewsItem & { stock_codes: string[] })[]>(
          `/api/vibe/news/batch?codes=${codes.join(',')}&limit=${limit}`
        )
    if (cached && result.data && result.data.length > 0) {
      const existing = cached.data.data as (NewsItem & { stock_codes: string[] })[]
      const merged = [...result.data, ...existing]
      const seen = new Map<string, NewsItem & { stock_codes: string[] }>()
      for (const item of merged) {
        const title = item.title
        if (!seen.has(title)) {
          seen.set(title, item)
        }
      }
      const deduped = Array.from(seen.values())
      deduped.sort((a, b) => (b.publish_time || '').localeCompare(a.publish_time || ''))
      cached.data.data = deduped
      cached.expire = Date.now() + 300000
      return cached.data
    }
    apiCache.set(key, { data: result, expire: Date.now() + 300000 })
    return result
  },

  async getAnnouncementsBatch(codes: string[], limit = 10) {
    if (codes.length === 0) return { success: true, data: [] as (Announcement & { stock_code: string })[], message: '' }
    return cachedGet<(Announcement & { stock_code: string })[]>(
      '/api/vibe/announcements/batch',
      { codes: codes.join(','), limit },
      300000
    )
  },

  // 板块模块
  async getSectors() {
    return cachedGet<SectorsData>('/api/vibe/sectors', undefined, 3600000)
  },

  // 批量行情
  async getQuotes(codes: string[]) {
    if (codes.length === 0) return { success: true, data: [] as StockQuote[], message: '' }
    return cachedGet<StockQuote[]>(
      '/api/vibe/quotes',
      { codes: codes.join(',') },
      30000
    )
  },

  // AI 对话（流式 NDJSON）
  async chatStream(
    messages: { role: string; content: string }[],
    context: string,
    onDelta: (text: string) => void,
    onError?: (msg: string) => void,
    signal?: AbortSignal
  ): Promise<void> {
    const authStore = (await import('@/stores/auth')).useAuthStore()
    const token = authStore.token || localStorage.getItem('auth-token') || ''
    const controller = new AbortController()
    const combinedSignal = signal || controller.signal

    try {
      console.log('[chatStream] sending request, token exists:', !!token)
      const resp = await fetch('/api/vibe/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ messages, context }),
        signal: combinedSignal,
      })

      console.log('[chatStream] response status:', resp.status, resp.ok)
      if (!resp.ok) {
        const errText = await resp.text()
        console.error('[chatStream] error response:', errText.substring(0, 200))
        throw new Error(`请求失败: ${resp.status}`)
      }

      const reader = resp.body?.getReader()
      if (!reader) {
        console.error('[chatStream] resp.body is null, cannot read stream')
        throw new Error('无法读取流式响应')
      }
      const decoder = new TextDecoder()
      let buf = ''
      let deltaCount = 0

      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        buf += decoder.decode(value, { stream: true })
        const lines = buf.split('\n')
        buf = lines.pop() ?? ''
        for (const line of lines) {
          const trimmed = line.trim()
          if (!trimmed) continue
          try {
            const ev = JSON.parse(trimmed)
            if (ev.type === 'delta') {
              onDelta(ev.text)
              deltaCount++
            }
            else if (ev.type === 'error' && onError) onError(ev.message)
            else if (ev.type === 'done') console.log('[chatStream] stream done event')
          } catch {
            // ignore parse errors
          }
        }
      }
      console.log('[chatStream] reading complete, total deltas:', deltaCount)
    } catch (e: any) {
      console.error('[chatStream] caught error:', e?.message || e)
      throw e
    } finally {
      controller.abort()
    }
  },

  // 研究记录（后端 MongoDB 存储，跨设备同步）
  async loadNotes(): Promise<Note[]> {
    try {
      const res = await ApiClient.get<{ success: boolean; data: Note[] }>('/api/vibe/notes')
      const list = Array.isArray(res) ? res : (res?.data ?? [])
      return Array.isArray(list) ? list : []
    } catch (e) {
      console.error('[loadNotes] 加载失败，回退到本地缓存:', e)
      try {
        const data = localStorage.getItem(NOTES_KEY)
        return data ? JSON.parse(data) : []
      } catch {
        return []
      }
    }
  },

  async saveNote(
    kind: string,
    title: string,
    content: string,
    meta?: { related_code?: string; related_strategy?: string; related_trade_id?: string }
  ): Promise<Note | null> {
    try {
      const note = await ApiClient.post<Note>('/api/vibe/notes', {
        kind, title, content,
        related_code: meta?.related_code,
        related_strategy: meta?.related_strategy,
        related_trade_id: meta?.related_trade_id,
      })
      return (note as unknown as Note) || null
    } catch (e) {
      console.error('[saveNote] 后端保存失败，回退到本地缓存:', e)
      // 回退到 localStorage
      const notes = this.loadNotesSync()
      const newNote: Note = {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        kind, title, content, ts: Date.now(),
      }
      const next = [newNote, ...notes].slice(0, MAX_NOTES)
      localStorage.setItem(NOTES_KEY, JSON.stringify(next))
      return newNote
    }
  },

  async deleteNote(id: string): Promise<boolean> {
    try {
      await ApiClient.delete<{ success: boolean }>(`/api/vibe/notes/${id}`)
      return true
    } catch (e) {
      console.error('[deleteNote] 后端删除失败，回退到本地缓存:', e)
      const notes = this.loadNotesSync().filter(n => n.id !== id)
      localStorage.setItem(NOTES_KEY, JSON.stringify(notes))
      return true
    }
  },

  async clearNotes(): Promise<boolean> {
    try {
      await ApiClient.delete<{ success: boolean }>('/api/vibe/notes')
      return true
    } catch (e) {
      console.error('[clearNotes] 后端清空失败，回退到本地缓存:', e)
      localStorage.removeItem(NOTES_KEY)
      return true
    }
  },

  // 同步本地加载（仅作后端不可用时的回退）
  loadNotesSync(): Note[] {
    try {
      const data = localStorage.getItem(NOTES_KEY)
      return data ? JSON.parse(data) : []
    } catch {
      return []
    }
  },

  // 关注股票（localStorage）
  loadWatchlist(): string[] {
    try {
      const data = localStorage.getItem(WATCHLIST_KEY)
      return data ? JSON.parse(data) : []
    } catch {
      return []
    }
  },

  addWatchlist(code: string): string[] {
    const list = this.loadWatchlist()
    const c = code.trim()
    if (!c || list.includes(c)) return list
    const next = [c, ...list].slice(0, MAX_WATCHLIST)
    localStorage.setItem(WATCHLIST_KEY, JSON.stringify(next))
    return next
  },

  removeWatchlist(code: string): string[] {
    const list = this.loadWatchlist().filter(c => c !== code)
    localStorage.setItem(WATCHLIST_KEY, JSON.stringify(list))
    return list
  },
}
