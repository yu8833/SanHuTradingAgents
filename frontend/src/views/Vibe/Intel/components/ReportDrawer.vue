<template>
  <el-drawer
    v-model="visible"
    title="研报详情"
    size="560px"
    :destroy-on-close="true"
    append-to-body
  >
    <div v-if="!item" class="drawer-empty">
      <el-empty description="暂无研报数据" :image-size="70" />
    </div>

    <div v-else class="report-detail">
      <h3 class="detail-title">{{ item.title }}</h3>

      <div class="detail-identity">
        <span v-if="item.stock_name" class="stock">{{ item.stock_name }} {{ item.stock_code }}</span>
        <span v-if="item.org" class="org">{{ item.org }}</span>
        <span v-if="item.industry" class="industry">{{ item.industry }}</span>
        <span class="date">{{ item.publish_date }}</span>
      </div>

      <el-descriptions :column="2" border size="small" class="field-grid">
        <el-descriptions-item label="券商">{{ item.org || '—' }}</el-descriptions-item>
        <el-descriptions-item label="分析师">{{ item.analysts?.join('、') || '—' }}</el-descriptions-item>
        <el-descriptions-item label="评级">
          <span :title="ratingTooltip">{{ item.rating || '—' }}</span>
          <em v-if="changeLabel" class="change" :class="changeTone">（{{ changeLabel }}）</em>
        </el-descriptions-item>
        <el-descriptions-item label="上次评级">{{ item.rating_prev || '—' }}</el-descriptions-item>
        <el-descriptions-item label="目标价">
          {{ item.target_price != null ? formatNum(item.target_price) : '未给目标价' }}
        </el-descriptions-item>
        <el-descriptions-item label="现价 / 上行空间">
          <template v-if="item.current_price != null">
            {{ formatNum(item.current_price) }}
            <span v-if="item.upside_pct != null" :class="['upside', item.upside_pct >= 0 ? 'up' : 'down']">
              （{{ item.upside_pct >= 0 ? '+' : '' }}{{ item.upside_pct }}%）
            </span>
          </template>
          <span v-else>—</span>
        </el-descriptions-item>
        <el-descriptions-item label="PDF 页数">{{ item.pages ?? '—' }}</el-descriptions-item>
        <el-descriptions-item label="发布日期">{{ item.publish_date || '—' }}</el-descriptions-item>
      </el-descriptions>

      <div class="section" v-if="hasEps">
        <div class="section-head">盈利预测（{{ epsSource }}）</div>
        <div class="eps-row">
          <div class="eps-cell" v-for="r in epsRows" :key="r.label">
            <span class="eps-label">{{ r.label }}</span>
            <span class="eps-value">{{ r.value }}</span>
          </div>
        </div>
      </div>

      <div class="section" v-if="item.reasons?.length">
        <div class="section-head">入选理由</div>
        <div class="reasons">
          <span v-for="r in item.reasons" :key="r" class="reason">{{ r }}</span>
        </div>
      </div>

      <div class="section" v-if="hasFactors">
        <div class="section-head">评分依据</div>
        <div class="factor-list">
          <div class="factor-row" v-for="r in factorRows" :key="r.key">
            <span class="factor-label">{{ r.label }}</span>
            <div class="factor-bar">
              <div class="factor-fill" :style="{ width: Math.round(r.value / r.max * 100) + '%' }"></div>
            </div>
            <span class="factor-value">{{ r.value }}<em>/{{ r.max }}</em></span>
          </div>
        </div>
      </div>

      <div class="section" v-if="tushareRows.length">
        <div class="section-head">Tushare 交叉数据</div>
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item v-for="row in tushareRows" :key="row.label" :label="row.label">
            {{ row.value }}
          </el-descriptions-item>
        </el-descriptions>
      </div>

      <div class="section">
        <div class="section-head">一致预期（同花顺）</div>
        <div v-if="loading" class="section-loading">加载中…</div>
        <el-table
          v-else-if="consensus.length"
          :data="consensus"
          size="small"
          class="consensus-table"
        >
          <el-table-column prop="年度" label="年度" width="90" />
          <el-table-column prop="预测机构数" label="机构数" width="80" />
          <el-table-column prop="最小值" label="最小" />
          <el-table-column prop="均值" label="均值" />
          <el-table-column prop="最大值" label="最大" />
          <el-table-column prop="行业平均数" label="行业平均" />
        </el-table>
        <div v-else class="section-empty">暂无一致预期数据</div>
      </div>

      <div class="drawer-actions">
        <a
          v-if="item.pdf_url"
          :href="item.pdf_url"
          target="_blank"
          rel="noopener noreferrer"
          class="pdf-btn"
        >
          <el-icon><Document /></el-icon>
          查看 PDF 原文
        </a>
      </div>

      <p class="disclaimer">
        数据来源：东方财富研报中心 / Tushare report_rc / 同花顺一致预期。仅做信息归集与排序，不构成任何投资建议。
      </p>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Document } from '@element-plus/icons-vue'
import { vibeApi } from '@/api/vibe'
import type { ResearchReportItem } from '@/api/vibe'

const props = defineProps<{
  modelValue: boolean
  item: ResearchReportItem | null
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v)
})

const loading = ref(false)
const detail = ref<any>(null)

const changeLabel = computed(() => {
  switch (props.item?.rating_change) {
    case 'first': return '首次'
    case 'upgrade': return '上调'
    case 'downgrade': return '下调'
    case 'maintain': return '维持'
    default: return ''
  }
})

const changeTone = computed(() => {
  switch (props.item?.rating_change) {
    case 'first': return 'first'
    case 'upgrade': return 'up'
    case 'downgrade': return 'down'
    default: return 'flat'
  }
})

const ratingTooltip = '评级已标准化为 买入 > 增持 > 中性 > 减持 > 卖出；首次=此前无评级记录'

const formatNum = (n: number | null | undefined) => {
  if (n == null || Number.isNaN(n)) return '—'
  return Number.isInteger(n) ? String(n) : n.toFixed(2)
}

const epsRows = computed(() => {
  const e = props.item?.eps_forecast
  if (!e) return []
  if (props.item?.eps_period) {
    return [{ label: props.item.eps_period, value: formatNum(e.y1) }]
  }
  return [
    { label: '当年', value: formatNum(e.y1) },
    { label: '次年', value: formatNum(e.y2) },
    { label: '第三年', value: formatNum(e.y3) }
  ]
})

const epsSource = computed(() => props.item?.eps_period ? 'Tushare' : '东财')

const hasEps = computed(() => epsRows.value.some(r => r.value !== '—'))

const FACTOR_META: Record<string, { label: string; max: number }> = {
  target: { label: '目标价上行', max: 25 },
  rating: { label: '评级变动', max: 20 },
  forecast: { label: '盈利预测调整', max: 20 },
  depth: { label: '深度 / 篇幅', max: 15 },
  scarcity: { label: '覆盖稀缺', max: 10 },
  timeliness: { label: '时效性', max: 10 },
  heat: { label: '行业热度', max: 25 },
  tier: { label: '机构层级', max: 20 }
}

const factorRows = computed(() => {
  const f = props.item?.factors
  if (!f) return []
  const isIndustry = typeof f.heat === 'number'
  return Object.entries(FACTOR_META)
    .filter(([k]) => typeof f[k] === 'number')
    .map(([k, meta]) => ({
      key: k,
      label: meta.label,
      value: f[k] as number,
      max: k === 'depth' && isIndustry ? 20 : meta.max
    }))
})

const hasFactors = computed(() => factorRows.value.length > 0)

const consensus = computed<any[]>(() => detail.value?.consensus || [])

const tushareRows = computed<{ label: string; value: string }[]>(() => {
  const t = detail.value?.tushare
  if (!t) return []
  const rows: { label: string; value: string }[] = []
  const push = (label: string, v: any) => {
    if (v != null && v !== '') rows.push({ label, value: String(v) })
  }
  push('评级', t.rating)
  if (t.min_price != null || t.max_price != null) {
    push('目标价区间', `${t.min_price ?? '—'} ~ ${t.max_price ?? '—'}`)
  }
  push('EPS', t.eps)
  push('ROE', t.roe)
  push('EV/EBITDA', t.ev_ebitda)
  push('季度', t.quarter)
  return rows
})

const fetchDetail = async () => {
  const it = props.item
  if (!it) return
  loading.value = true
  detail.value = null
  try {
    const res = await vibeApi.getResearchReportDetail(
      it.info_code, it.stock_code, it.publish_date, it.org
    )
    detail.value = res?.data || null
  } catch (e) {
    console.warn('加载研报详情失败:', e)
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.modelValue, props.item?.info_code],
  ([open]) => {
    if (open && props.item) fetchDetail()
  }
)
</script>

<style scoped lang="scss">
.drawer-empty {
  padding: 40px 0;
}

.report-detail {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.detail-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--el-text-color-primary);
}

.detail-identity {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 13px;
  color: var(--el-text-color-secondary);

  .stock { color: var(--el-text-color-primary); font-weight: 600; }
  .org { color: var(--el-color-primary); }
  .date { font-family: var(--app-font-mono); }
}

.change {
  font-style: normal;
  font-weight: 600;
  margin-left: 2px;

  &.first { color: #b8860b; }
  &.up { color: var(--app-up, #e0443e); }
  &.down { color: var(--app-down, #1a9c63); }
  &.flat { color: var(--el-text-color-placeholder); }
}

.upside.up { color: var(--app-up, #e0443e); }
.upside.down { color: var(--app-down, #1a9c63); }

.section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.section-head {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
  padding-left: 8px;
  border-left: 3px solid var(--el-color-primary);
  line-height: 1.2;
}

.eps-row {
  display: flex;
  gap: 10px;
}

.eps-cell {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 10px 8px;
  border-radius: 8px;
  background: var(--el-fill-color-light);

  .eps-label {
    font-size: 12px;
    color: var(--el-text-color-secondary);
  }

  .eps-value {
    font-family: var(--app-font-mono);
    font-size: 15px;
    font-weight: 600;
    color: var(--el-text-color-primary);
  }
}

.reasons {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.reason {
  font-size: 12px;
  line-height: 1.6;
  padding: 2px 9px;
  border-radius: 10px;
  background: var(--el-fill-color-light);
  color: var(--el-text-color-regular);
}

.factor-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.factor-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
}

.factor-label {
  width: 100px;
  flex: 0 0 auto;
  color: var(--el-text-color-secondary);
}

.factor-bar {
  flex: 1;
  height: 6px;
  border-radius: 3px;
  background: var(--el-fill-color-light);
  overflow: hidden;
}

.factor-fill {
  height: 100%;
  border-radius: 3px;
  background: var(--el-color-primary);
}

.factor-value {
  width: 56px;
  text-align: right;
  font-family: var(--app-font-mono);
  color: var(--el-text-color-regular);

  em {
    font-style: normal;
    color: var(--el-text-color-placeholder);
  }
}

.section-loading,
.section-empty {
  font-size: 13px;
  color: var(--el-text-color-placeholder);
  padding: 10px 4px;
}

.consensus-table {
  font-size: 12px;
}

.drawer-actions {
  display: flex;
  gap: 10px;
  padding-top: 4px;
}

.pdf-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 16px;
  border-radius: 7px;
  background: var(--el-color-primary);
  color: #fff;
  font-size: 13px;
  text-decoration: none;
  transition: opacity 0.15s ease;

  &:hover { opacity: 0.9; }
}

.disclaimer {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--el-text-color-placeholder);
}
</style>
