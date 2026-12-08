<template>
  <div class="research-radar-page">
    <div class="page-hero">
      <div class="page-hero-main">
        <div class="page-hero-icon">
          <el-icon :size="26"><Document /></el-icon>
        </div>
        <div class="page-hero-text">
          <h2 class="page-hero-title">{{ titleDate }} · 研报雷达</h2>
          <p class="page-hero-sub">东财研报 · 按价值分排序，先读最值得读的</p>
        </div>
      </div>
      <div class="page-hero-meta">
        <span class="page-hero-tag">更新于 {{ updatedAt || '—' }}</span>
        <el-button
          type="primary"
          plain
          :icon="Refresh"
          :loading="refreshing"
          :disabled="!authStore.token"
          :title="authStore.token ? '' : '登录后可手动刷新'"
          @click="refresh"
        >
          刷新
        </el-button>
      </div>
    </div>

    <div class="status-bar">
      <div class="status-info">
        <span class="status-num">{{ kpis.total }}</span> 篇有效研报
        <template v-if="scope !== 'macro'">
          <span class="status-sep">·</span>
          重点 <span class="status-num">{{ kpis.listed }}</span> 篇
        </template>
        <span class="status-sep">·</span>
        近 <span class="status-num">{{ window }}</span> 日
        <span class="status-sep">·</span>
        数据源 东财{{ sourceOk ? '正常' : '异常' }} / Tushare{{ tushareLabel }}
        <span v-if="data?.cached" class="status-chip">缓存</span>
        <span v-if="data?.degraded" class="status-chip warn">数据延迟</span>
      </div>
    </div>

    <div class="kpi-row" v-if="data && scope !== 'macro'">
      <div class="kpi-card">
        <div class="kpi-grades">
          <span class="g g-s" title="S：价值分 ≥80">S {{ kpis.grades.S }}</span>
          <span class="g g-a" title="A：价值分 65-79">A {{ kpis.grades.A }}</span>
          <span class="g g-b" title="B：价值分 50-64">B {{ kpis.grades.B }}</span>
          <span class="g g-c" title="C：价值分 <50，仅观察">C {{ kpis.grades.C }}</span>
        </div>
        <div class="kpi-label" title="按价值分划分的 S/A/B/C 档位数量">档位分布</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-value">{{ kpis.with_target }}</div>
        <div class="kpi-label" title="给出目标价的研报数量（东财 + Tushare 补充）">目标价覆盖</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-value">{{ kpis.first_coverage }}</div>
        <div class="kpi-label" title="此前无评级记录、首次被覆盖的研报">首次覆盖</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-value kpi-text">{{ kpis.hot_industry || '—' }}</div>
        <div class="kpi-label">最热行业</div>
      </div>
    </div>

    <div class="scope-tabs">
      <button
        v-for="tab in scopeTabs"
        :key="tab.key"
        class="scope-tab"
        :class="{ active: tab.key === scope }"
        @click="switchScope(tab.key)"
      >{{ tab.label }}</button>
    </div>

    <div class="filter-bar">
      <div class="filter-group">
        <span class="filter-label">范围</span>
        <button
          v-for="w in windowOptions"
          :key="w.value"
          class="chip"
          :class="{ active: window === w.value }"
          @click="setWindow(w.value)"
        >{{ w.label }}</button>
      </div>

      <div class="filter-group" v-if="scope !== 'macro'">
        <span class="filter-label">标签</span>
        <button
          v-for="t in tagOptions"
          :key="t.value"
          class="chip"
          :class="{ active: tag === t.value }"
          @click="setTag(t.value)"
        >{{ t.label }}</button>
      </div>

      <div class="filter-group" v-if="scope !== 'macro' && industryOptions.length">
        <span class="filter-label">行业</span>
        <el-select v-model="industry" size="small" class="industry-select">
          <el-option label="全部" value="" />
          <el-option v-for="ind in industryOptions" :key="ind" :label="ind" :value="ind" />
        </el-select>
      </div>
    </div>

    <div v-if="loading && !data" class="skeleton-wrap">
      <div v-for="i in 6" :key="i" class="skeleton-item"></div>
    </div>

    <div v-else-if="error && !data" class="error-state">
      <el-empty description="研报加载失败，请点击刷新重试" :image-size="80">
        <el-button type="primary" @click="load">
          <el-icon><Refresh /></el-icon>
          重新加载
        </el-button>
      </el-empty>
    </div>

    <template v-else>
      <div v-if="scope === 'macro'" class="macro-note">
        宏观策略研报不参与个股评分，按发布时间倒序展示。
      </div>

      <div v-if="!items.length" class="empty-state">
        <el-empty description="当前范围内暂无可展示研报">
          <el-button @click="refresh">刷新数据</el-button>
        </el-empty>
      </div>

      <div v-else class="report-list">
        <div class="list-head">
          <el-icon><Reading /></el-icon>
          <span>{{ scope === 'macro' ? '宏观策略（按时间倒序）' : scopeLabel + '价值榜' }}</span>
          <span class="list-count">共 {{ items.length }} 篇</span>
        </div>
        <ReportCard
          v-for="item in primaryItems"
          :key="item.info_code || item.title"
          :item="item"
          @open="openDetail"
        />

        <template v-if="observationItems.length">
          <div v-if="!primaryItems.length" class="empty-primary-tip">
            当前筛选下暂无 S/A/B 级研报，可展开下方 C 观察档。
          </div>
          <button class="obs-toggle" @click="showObservation = !showObservation">
            <el-icon>
              <ArrowUp v-if="showObservation" />
              <ArrowDown v-else />
            </el-icon>
            {{ showObservation ? '收起' : '展开' }} C 观察档 {{ observationItems.length }} 篇
            <span class="obs-tip">价值分 &lt;50，仅供延伸阅读</span>
          </button>
          <template v-if="showObservation">
            <ReportCard
              v-for="item in observationItems"
              :key="item.info_code || item.title"
              :item="item"
              @open="openDetail"
            />
          </template>
        </template>
      </div>

      <p class="page-footer">
        数据来源：东方财富研报中心 / Tushare report_rc · 生成于 {{ updatedAt || '—' }} ·
        分数仅用于排序与分档，不代表投资建议，不构成买卖依据。
      </p>
    </template>

    <ReportDrawer v-model="drawerVisible" :item="selectedItem" />
  </div>
</template>

<script setup lang="ts">
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowDown, ArrowUp, Document, Reading, Refresh } from '@element-plus/icons-vue'
import { vibeApi } from '@/api/vibe'
import type { ResearchRadarData, ResearchReportItem } from '@/api/vibe'
import { formatBeijingDateTimeMinute } from '@/utils/datetime'
import { useAuthStore } from '@/stores/auth'
import ReportCard from './components/ReportCard.vue'
import ReportDrawer from './components/ReportDrawer.vue'

defineOptions({ name: 'ResearchRadar' })

type Scope = 'stock' | 'industry' | 'macro'

const authStore = useAuthStore()

const titleDate = ref('')
const scope = ref<Scope>('stock')
const window = ref(3)
const tag = ref('all')
const industry = ref('')

const data = ref<ResearchRadarData | null>(null)
const loading = ref(false)
const error = ref(false)
const refreshing = ref(false)

const selectedItem = ref<ResearchReportItem | null>(null)
const drawerVisible = ref(false)
const showObservation = ref(false)

const scopeTabs: { key: Scope; label: string }[] = [
  { key: 'stock', label: '个股研报' },
  { key: 'industry', label: '行业研报' },
  { key: 'macro', label: '宏观策略' }
]

const windowOptions = [
  { value: 1, label: '今日' },
  { value: 3, label: '近 3 日' },
  { value: 7, label: '近 7 日' }
]

const tagOptions = [
  { value: 'all', label: '全部' },
  { value: 'target', label: '目标价' },
  { value: 'first', label: '首次覆盖' },
  { value: 'upgrade', label: '评级上调' },
  { value: 'deep', label: '深度' }
]

const allItems = computed<ResearchReportItem[]>(() => data.value?.items || [])

const cutoffStr = computed(() => {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - (window.value - 1))
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
})

const windowItems = computed<ResearchReportItem[]>(() => {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  const todayStr = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  return allItems.value.filter(i => (i.publish_date || todayStr) >= cutoffStr.value)
})

const matchTag = (i: ResearchReportItem, t: string) => {
  if (t === 'target') return i.target_price != null
  if (t === 'first') return i.rating_change === 'first'
  if (t === 'upgrade') return i.rating_change === 'upgrade'
  if (t === 'deep') return (i.title || '').includes('深度') || (i.pages || 0) >= 10
  return true
}

const items = computed<ResearchReportItem[]>(() => {
  let list = windowItems.value
  if (scope.value !== 'macro') {
    if (industry.value) list = list.filter(i => i.industry === industry.value)
    if (tag.value !== 'all') list = list.filter(i => matchTag(i, tag.value))
  }
  return list.slice(0, 300)
})

const primaryItems = computed(() => items.value.filter(i => i.grade !== 'C'))
const observationItems = computed(() => items.value.filter(i => i.grade === 'C'))

const kpis = computed(() => {
  const wi = windowItems.value
  const gradeOf = (g: string) => wi.filter(i => i.grade === g).length
  const indCount: Record<string, number> = {}
  wi.forEach(i => { if (i.industry) indCount[i.industry] = (indCount[i.industry] || 0) + 1 })
  const hot = Object.entries(indCount).sort((a, b) => b[1] - a[1])[0]?.[0] || '—'
  return {
    total: wi.length,
    listed: wi.filter(i => i.grade === 'S' || i.grade === 'A' || i.grade === 'B').length,
    observation: gradeOf('C'),
    with_target: wi.filter(i => i.target_price != null).length,
    first_coverage: wi.filter(i => i.rating_change === 'first').length,
    hot_industry: hot,
    grades: { S: gradeOf('S'), A: gradeOf('A'), B: gradeOf('B'), C: gradeOf('C') }
  }
})

const updatedAt = computed(() =>
  data.value?.generated_at ? formatBeijingDateTimeMinute(data.value.generated_at) : ''
)
const sourceOk = computed(() => data.value?.source_status?.eastmoney === 'ok')
const tushareLabel = computed(() => {
  const s = data.value?.source_status?.tushare
  if (s === 'ok') return '正常'
  if (s === 'stale') return '数据滞后'
  return '未就绪'
})

const scopeLabel = computed(() => scopeTabs.find(t => t.key === scope.value)?.label || '研报')

const industryOptions = computed(() => {
  const facet = data.value?.facets?.industries
  if (facet?.length) {
    const names = facet.map(i => i.name)
    if (industry.value && !names.includes(industry.value)) names.push(industry.value)
    return names
  }
  const set = new Set<string>()
  allItems.value.forEach(i => { if (i.industry) set.add(i.industry) })
  if (industry.value) set.add(industry.value)
  return Array.from(set)
})

const load = async () => {
  loading.value = true
  error.value = false
  try {
    const res = await vibeApi.getResearchRadar({
      scope: scope.value,
      window: 7,
      industry: '',
      tag: 'all',
      limit: 500
    })
    data.value = (res as any)?.data || null
  } catch (e: any) {
    error.value = true
    console.error('加载研报雷达失败:', e)
  } finally {
    loading.value = false
  }
}

const switchScope = (s: Scope) => {
  if (scope.value === s) return
  scope.value = s
  industry.value = ''
  tag.value = 'all'
  load()
}

const setWindow = (w: number) => {
  if (window.value === w) return
  window.value = w
}

const setTag = (t: string) => {
  if (tag.value === t) return
  tag.value = t
}

// 本地筛选变化时收起 C（观察）折叠区，避免误以为列表为空
watch([scope, window, tag, industry], () => {
  showObservation.value = false
})

const refresh = async () => {
  if (!authStore.token) {
    ElMessage.warning('登录后可手动刷新')
    return
  }
  refreshing.value = true
  try {
    await vibeApi.refreshResearchRadar(scope.value)
    await load()
    ElMessage.success('已刷新')
  } catch (e: any) {
    ElMessage.error(e?.message || '刷新失败')
  } finally {
    refreshing.value = false
  }
}

const openDetail = (item: ResearchReportItem) => {
  selectedItem.value = item
  drawerVisible.value = true
}

onMounted(() => {
  vibeApi.getLatestTradeDate().then((d) => { if (d) titleDate.value = d })
  load()
})

// keep-alive 恢复：静默确认最新（前端缓存命中时零请求成本）
let inited = false
onActivated(() => {
  if (inited) load()
  inited = true
})
</script>

<style scoped lang="scss">
.research-radar-page {
  padding: 4px 8px;
  max-width: 1120px;
  margin: 0 auto;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
}

.status-bar {
  padding: 12px 16px;
  background: var(--el-fill-color-light);
  border-radius: 8px;
  margin-bottom: 18px;
  font-size: 13px;
  color: var(--el-text-color-regular);
}

.status-num {
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.status-sep {
  margin: 0 8px;
  color: var(--el-text-color-placeholder);
}

.status-chip {
  margin-left: 10px;
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 10px;
  background: var(--el-color-success-light-9);
  color: #389e0d;

  &.warn {
    background: var(--el-color-warning-light-9);
    color: #d46b08;
  }
}

.kpi-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
  margin-bottom: 18px;
}

.kpi-card {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 12px 16px;
  background: var(--el-bg-color);
}

.kpi-value {
  font-size: 24px;
  font-weight: 700;
  color: var(--el-text-color-primary);
  line-height: 1.2;

  &.kpi-text {
    font-size: 18px;
  }
}

.kpi-label {
  margin-top: 4px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.kpi-grades {
  display: flex;
  align-items: baseline;
  gap: 10px;
  line-height: 1.2;
}

.g {
  font-size: 17px;
  font-weight: 700;
  color: var(--el-text-color-regular);

  &.g-s { color: #c0392b; }
  &.g-a { color: #d48806; }
  &.g-b { color: #1677ff; }
  &.g-c { color: var(--el-text-color-placeholder); font-weight: 500; }
}

.scope-tabs {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}

.scope-tab {
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid var(--el-border-color);
  background: var(--el-bg-color);
  color: var(--el-text-color-regular);
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s ease;
  font-family: inherit;

  &:hover { border-color: var(--el-color-primary); color: var(--el-color-primary); }

  &.active {
    background: var(--el-color-primary);
    border-color: var(--el-color-primary);
    color: #fff;
  }
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 18px;
  margin-bottom: 18px;
  padding: 10px 14px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  background: var(--el-bg-color);
}

.filter-group {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.filter-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-right: 2px;
}

.chip {
  padding: 4px 12px;
  border-radius: 20px;
  border: 1px solid var(--el-border-color);
  background: var(--el-bg-color);
  color: var(--el-text-color-regular);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s ease;
  font-family: inherit;

  &:hover { border-color: var(--el-color-primary); color: var(--el-color-primary); }

  &.active {
    background: var(--el-color-primary-light-9);
    border-color: var(--el-color-primary);
    color: var(--el-color-primary);
    font-weight: 600;
  }
}

.industry-select {
  width: 150px;
}

.skeleton-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.skeleton-item {
  height: 96px;
  border-radius: 10px;
  background: linear-gradient(90deg, #f0f0f0 25%, #e0e0e0 50%, #f0f0f0 75%);
  background-size: 200% 100%;
  animation: skeleton-loading 1.5s infinite;
}

@keyframes skeleton-loading {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}

.error-state,
.empty-state {
  padding: 40px 20px;
  text-align: center;
}

.macro-note {
  font-size: 13px;
  color: var(--el-text-color-secondary);
  background: var(--el-fill-color-light);
  border-radius: 8px;
  padding: 8px 14px;
  margin-bottom: 14px;
}

.report-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.list-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--el-text-color-primary);
  padding: 2px 4px;

  .list-count {
    margin-left: auto;
    font-size: 12px;
    font-weight: 400;
    color: var(--el-text-color-secondary);
  }
}

.empty-primary-tip {
  padding: 10px 12px;
  margin-top: 4px;
  text-align: center;
  font-size: 13px;
  color: var(--el-text-color-secondary);
  background: var(--el-fill-color-light);
  border-radius: 8px;
}

.obs-toggle {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  width: 100%;
  margin-top: 4px;
  padding: 9px 12px;
  border: 1px dashed var(--el-border-color);
  border-radius: 10px;
  background: var(--el-fill-color-lighter);
  color: var(--el-text-color-regular);
  font-size: 13px;
  font-family: inherit;
  cursor: pointer;
  transition: all 0.15s ease;

  &:hover {
    border-color: var(--el-color-primary);
    color: var(--el-color-primary);
  }

  .obs-tip {
    font-size: 12px;
    color: var(--el-text-color-placeholder);
  }
}

.page-footer {
  margin: 22px 0 8px;
  text-align: center;
  font-size: 12px;
  line-height: 1.7;
  color: var(--el-text-color-placeholder);
}

@media (max-width: 720px) {
  .kpi-row {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>
