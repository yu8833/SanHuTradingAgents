<template>
  <div class="report-card" :class="gradeClass" @click="$emit('open', item)">
    <div class="grade-col">
      <div class="grade-badge">{{ badgeText }}</div>
      <div v-if="item.score != null" class="score">{{ item.score }}</div>
    </div>

    <div class="body">
      <div class="title" :title="item.title">{{ item.title }}</div>

      <div class="identity">
        <span v-if="item.stock_name" class="stock">{{ item.stock_name }}</span>
        <span v-if="item.stock_code" class="code">{{ item.stock_code }}</span>
        <span v-if="!item.stock_name && item.industry" class="industry">{{ item.industry }}</span>
        <span v-if="item.org" class="org">{{ item.org }}</span>
        <span v-if="item.rating" class="rating" :title="ratingTooltip">
          {{ item.rating }}<em v-if="changeLabel" :class="['change', changeTone]">({{ changeLabel }})</em>
        </span>
        <span class="date">{{ item.publish_date }}</span>
        <span v-if="item.pages" class="pages">{{ item.pages }} 页</span>
        <span
          v-if="item.source === 'tushare'"
          class="src-tag"
          title="该研报来自 Tushare report_rc 快照，东财暂无原文"
        >Tushare</span>
      </div>

      <div class="metrics">
        <span
          v-if="item.target_price != null"
          class="metric"
          title="目标价与现价的上行空间（由研报目标价与实时行情计算）"
        >
          目标价 {{ formatNum(item.target_price) }}
          <span v-if="item.upside_pct != null" :class="['upside', item.upside_pct >= 0 ? 'up' : 'down']">
            （{{ item.upside_pct >= 0 ? '+' : '' }}{{ item.upside_pct }}%）
          </span>
        </span>
        <span v-else class="metric muted" title="该研报与补充数据源均未给出目标价">未给目标价</span>
        <span v-if="item.eps_forecast?.y1 != null" class="metric eps" title="机构盈利预测 EPS（东财 / Tushare）">
          EPS {{ formatNum(item.eps_forecast.y1) }}
        </span>
      </div>

      <div v-if="item.reasons?.length" class="reasons">
        <span v-for="r in item.reasons.slice(0, 3)" :key="r" class="reason">{{ r }}</span>
      </div>
    </div>

    <div class="actions" @click.stop>
      <a
        v-if="item.pdf_url"
        :href="item.pdf_url"
        target="_blank"
        rel="noopener noreferrer"
        class="act-btn primary"
      >PDF 原文</a>
      <span v-else-if="item.source === 'tushare'" class="act-btn disabled">暂无原文</span>
      <button class="act-btn" @click="$emit('open', item)">详情</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { ResearchReportItem } from '@/api/vibe'

const props = defineProps<{ item: ResearchReportItem }>()
defineEmits<{ (e: 'open', item: ResearchReportItem): void }>()

const badgeText = computed(() => props.item.grade || '研')

const gradeClass = computed(() => {
  const g = props.item.grade
  if (g === 'S') return 'grade-s'
  if (g === 'A') return 'grade-a'
  if (g === 'B') return 'grade-b'
  if (g === 'C') return 'grade-c'
  return 'grade-macro'
})

const changeLabel = computed(() => {
  switch (props.item.rating_change) {
    case 'first': return '首次'
    case 'upgrade': return '上调'
    case 'downgrade': return '下调'
    case 'maintain': return '维持'
    default: return ''
  }
})

const changeTone = computed(() => {
  switch (props.item.rating_change) {
    case 'first': return 'first'
    case 'upgrade': return 'up'
    case 'downgrade': return 'down'
    default: return 'flat'
  }
})

const ratingTooltip = computed(() =>
  '评级已标准化为 买入 > 增持 > 中性 > 减持 > 卖出；首次=此前无评级记录，上调/下调由前后档位比较得出'
)

const formatNum = (n: number) => {
  if (n == null || Number.isNaN(n)) return '—'
  return Number.isInteger(n) ? String(n) : n.toFixed(2)
}
</script>

<style scoped lang="scss">
.report-card {
  display: flex;
  align-items: stretch;
  gap: 14px;
  padding: 14px 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  background: var(--el-bg-color);
  cursor: pointer;
  transition: box-shadow 0.2s ease, transform 0.2s ease, border-color 0.2s ease;

  &:hover {
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.08);
    transform: translateY(-1px);
    border-color: var(--el-color-primary-light-5);
  }
}

.grade-col {
  flex: 0 0 54px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.grade-badge {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
  font-weight: 700;
  color: #fff;
  letter-spacing: 1px;
}

.score {
  font-family: var(--app-font-mono);
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.grade-s .grade-badge { background: #c9a227; }
.grade-a .grade-badge { background: #2f6fed; }
.grade-b .grade-badge { background: #8a94a6; }
.grade-c .grade-badge { background: #b8bfc9; color: #4a5568; }
.grade-macro .grade-badge { background: #7a8aa0; font-size: 15px; }

.body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.title {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--el-text-color-primary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.identity {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);

  .stock {
    color: var(--el-text-color-primary);
    font-weight: 600;
  }

  .code {
    font-family: var(--app-font-mono);
    color: var(--el-text-color-secondary);
  }

  .org {
    color: var(--el-color-primary);
  }

  .industry {
    color: var(--el-text-color-regular);
  }

  .date {
    font-family: var(--app-font-mono);
  }

  .src-tag {
    font-size: 11px;
    padding: 0 6px;
    border-radius: 4px;
    background: var(--el-color-primary-light-9);
    color: var(--el-color-primary);
  }

  .change {
    font-style: normal;
    margin-left: 2px;
    font-weight: 600;
  }

  .change.first { color: #b8860b; }
  .change.up { color: var(--app-up, #e0443e); }
  .change.down { color: var(--app-down, #1a9c63); }
  .change.flat { color: var(--el-text-color-placeholder); }
}

.metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 12px;
  color: var(--el-text-color-regular);

  .metric.muted {
    color: var(--el-text-color-placeholder);
  }

  .upside.up { color: var(--app-up, #e0443e); }
  .upside.down { color: var(--app-down, #1a9c63); }
  .eps { font-family: var(--app-font-mono); }
}

.reasons {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.reason {
  font-size: 12px;
  line-height: 1.6;
  padding: 1px 8px;
  border-radius: 10px;
  background: var(--el-fill-color-light);
  color: var(--el-text-color-regular);
}

.actions {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 8px;
}

.act-btn {
  font-size: 12px;
  line-height: 1;
  padding: 7px 12px;
  border-radius: 6px;
  border: 1px solid var(--el-border-color);
  background: var(--el-bg-color);
  color: var(--el-text-color-regular);
  cursor: pointer;
  text-decoration: none;
  text-align: center;
  white-space: nowrap;
  transition: all 0.15s ease;

  &:hover {
    border-color: var(--el-color-primary);
    color: var(--el-color-primary);
  }

  &.primary {
    border-color: var(--el-color-primary);
    color: var(--el-color-primary);
  }

  &.disabled {
    color: var(--el-text-color-placeholder);
    border-style: dashed;
    cursor: default;
  }
}

@media (max-width: 720px) {
  .report-card {
    flex-wrap: wrap;
  }
  .actions {
    flex-direction: row;
    flex: 1 0 100%;
    justify-content: flex-end;
  }
}
</style>
