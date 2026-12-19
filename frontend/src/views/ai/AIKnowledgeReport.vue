<template>
  <div class="kb-report">
    <PageHeader
      title="知识报表"
      subtitle="看看知识库到底有没有用：命中率、回答准确率、单次问答成本，以及最近问答的来源核对与人工标注"
    >
      <template #extra>
        <a-button :loading="loading" @click="refresh">
          <ReloadOutlined />
          刷新
        </a-button>
      </template>
    </PageHeader>

    <!-- 筛选 -->
    <a-card :bordered="false" class="section filter-card">
      <div class="filter-row">
        <div class="filter-item">
          <span class="filter-label">机器人</span>
          <a-select
            v-model:value="botId"
            placeholder="全部机器人"
            style="width: 240px"
            allow-clear
            show-search
            option-filter-prop="label"
            :loading="botsLoading"
            @change="load"
          >
            <a-select-option v-for="b in bots" :key="b.id" :value="b.id" :label="botOptionLabel(b)">
              {{ botOptionLabel(b) }}
            </a-select-option>
          </a-select>
        </div>
        <div class="filter-item">
          <span class="filter-label">时间范围</span>
          <a-radio-group v-model:value="days" button-style="solid" @change="load">
            <a-radio-button v-for="opt in dayOptions" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </a-radio-button>
          </a-radio-group>
        </div>
        <span class="filter-spacer" />
        <span class="hint">
          <template v-if="loadedAtText">更新于 {{ loadedAtText }} · </template>
          共 {{ fmtInt(summaryView.calls) }} 次调用 / 最近 {{ recent.length }} 条问答
        </span>
      </div>
    </a-card>

    <a-alert
      v-if="loadError"
      type="error"
      show-icon
      class="section-gap"
      :message="loadError"
      description="页面会先按空数据展示；后端服务或网络恢复后点「刷新」即可。"
    >
      <template #action>
        <a-button size="small" type="primary" @click="refresh">重试</a-button>
      </template>
    </a-alert>

    <!-- 四张核心指标卡 -->
    <a-row :gutter="16" class="metric-row">
      <a-col :xs="24" :sm="12" :xl="6" class="metric-col">
        <a-card :bordered="false" class="metric-card">
          <div class="metric-head">
            <span class="metric-title">知识库命中率</span>
            <a-tooltip title="命中率 = 检索命中次数 ÷ 检索尝试次数；只统计走检索链路的调用，小知识库的全量拼接不计入分母。">
              <QuestionCircleOutlined class="metric-info" />
            </a-tooltip>
          </div>
          <div class="metric-value" :class="{ 'is-empty': summaryView.hitRate === null }">
            {{ summaryView.hitRate === null ? '暂无数据' : fmtPercent(summaryView.hitRate) }}
          </div>
          <div class="metric-sub">
            <template v-if="summaryView.retrievalAttempts > 0">
              检索 {{ fmtInt(summaryView.retrievalAttempts) }} 次 · 命中 {{ fmtInt(summaryView.retrievalHits) }} 次
            </template>
            <template v-else>所选范围内没有发生知识库检索</template>
          </div>
          <div class="metric-extra">
            全量拼接 {{ fmtInt(summaryView.fullInjectionCalls) }} 次 · 知识库调用 {{ fmtInt(summaryView.kbCalls) }} 次
          </div>
          <div class="metric-def">
            口径：命中率 = 检索命中次数 ÷ 检索尝试次数；只统计走检索链路的调用（含未命中与退回全量），全量拼接不计入分母。
          </div>
        </a-card>
      </a-col>

      <a-col :xs="24" :sm="12" :xl="6" class="metric-col">
        <a-card :bordered="false" class="metric-card">
          <div class="metric-head">
            <span class="metric-title">回答准确率</span>
            <a-tooltip title="准确率 = 标为「正确」的次数 ÷ 已标注的成功回答数；没有人工标注时不出数。">
              <QuestionCircleOutlined class="metric-info" />
            </a-tooltip>
          </div>
          <div class="metric-value" :class="{ 'is-empty': summaryView.accuracyRate === null }">
            {{ summaryView.accuracyRate === null ? '暂无标注' : fmtPercent(summaryView.accuracyRate) }}
          </div>
          <div class="metric-sub">
            <template v-if="summaryView.labeledCount > 0">
              已标注 {{ fmtInt(summaryView.labeledCount) }} 条 · 正确 {{ fmtInt(summaryView.correctCount) }} 条
              <template v-if="summaryView.labelCoverage !== null"> · 标注覆盖率 {{ fmtPercent(summaryView.labelCoverage) }}</template>
            </template>
            <template v-else>还没有人工标注（可在下方最近问答里标正确 / 错误）</template>
          </div>
          <div class="metric-extra">
            成功调用 {{ fmtInt(summaryView.successfulCalls) }} 次 · 失败 {{ fmtInt(Math.max(summaryView.calls - summaryView.successfulCalls, 0)) }} 次
          </div>
          <div class="metric-def">
            口径：准确率 = 标为「正确」的次数 ÷ 已标注的成功回答数；只统计成功且有标注的样本，未标注不参与分母。
          </div>
        </a-card>
      </a-col>

      <a-col :xs="24" :sm="12" :xl="6" class="metric-col">
        <a-card :bordered="false" class="metric-card">
          <div class="metric-head">
            <span class="metric-title">单次问答成本</span>
            <a-tooltip title="单次问答成本 = 折合消耗 token ÷ 调用次数（含失败调用）；成功调用均值以成功次数为分母。">
              <QuestionCircleOutlined class="metric-info" />
            </a-tooltip>
          </div>
          <div class="metric-value" :class="{ 'is-empty': summaryView.avgCostPerCall === null }">
            {{ summaryView.avgCostPerCall === null ? '暂无数据' : `${fmtAvg(summaryView.avgCostPerCall)} token` }}
          </div>
          <div class="metric-sub">
            <template v-if="summaryView.calls > 0">
              每次调用平均 · 成功调用平均
              {{ summaryView.avgCostPerSuccess === null ? '—' : `${fmtAvg(summaryView.avgCostPerSuccess)} token` }}
            </template>
            <template v-else>还没有调用记录，无法计算成本</template>
          </div>
          <div class="metric-extra">
            输入 {{ fmtInt(summaryView.tokensIn) }} · 输出 {{ fmtInt(summaryView.tokensOut) }} token
          </div>
          <div class="metric-def">
            口径：单次问答成本 = 折合消耗 token ÷ 调用次数（含失败调用）；成功调用均值以成功次数为分母。
          </div>
        </a-card>
      </a-col>

      <a-col :xs="24" :sm="12" :xl="6" class="metric-col">
        <a-card :bordered="false" class="metric-card">
          <div class="metric-head">
            <span class="metric-title">总消耗 / 调用数</span>
            <a-tooltip title="总消耗为平台计费口径下的折合 token（输入 + 输出折算）；调用次数包含失败调用。">
              <QuestionCircleOutlined class="metric-info" />
            </a-tooltip>
          </div>
          <div class="metric-value" :class="{ 'is-empty': summaryView.calls === 0 }">
            {{ summaryView.calls === 0 ? '暂无数据' : `${formatTokens(summaryView.costTokens)} token` }}
          </div>
          <div class="metric-sub">
            <template v-if="summaryView.calls > 0">
              {{ fmtInt(summaryView.calls) }} 次调用 · 成功 {{ fmtInt(summaryView.successfulCalls) }} 次
            </template>
            <template v-else>所选范围内还没有 AI 调用</template>
          </div>
          <div class="metric-extra">
            重排调用 {{ fmtInt(summaryView.rerankCalls) }} 次 · 折合消耗 {{ fmtInt(summaryView.costTokens) }} token
          </div>
          <div class="metric-def">
            口径：总消耗为平台计费口径下的折合 token（输入 + 输出折算）；调用次数包含失败调用。
          </div>
        </a-card>
      </a-col>
    </a-row>

    <div class="report-note">
      <InfoCircleOutlined />
      <span>
        比率范围 0–100%，「暂无数据 / 暂无标注」和表格里的「—」都表示所选范围内没有对应样本。
        标注覆盖率 {{ fmtPercent(summaryView.labelCoverage) }}（已标注成功回答 ÷ 成功调用）；引用标注覆盖率
        {{ fmtPercent(summaryView.citationCoverage) }}（成功且命中知识库的回答里，至少一条来源被答案正文标注的比例）。
      </span>
    </div>

    <!-- 按天统计 -->
    <a-card :bordered="false" class="section">
      <template #title>按天统计</template>
      <template #extra>
        <span class="hint">按 UTC 日期分组 · 共 {{ byDay.length }} 天</span>
      </template>
      <a-table
        :columns="dayColumns"
        :data-source="byDay"
        :loading="loading"
        :pagination="false"
        :locale="{ emptyText: '所选范围内暂无按天数据' }"
        :scroll="{ x: 820 }"
        :row-key="dayRowKey"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'date'">
            <span class="nowrap">{{ dayLabel(record) }}</span>
          </template>
          <template v-else-if="column.key === 'calls'">{{ fmtInt(record.calls) }}</template>
          <template v-else-if="column.key === 'successful_calls'">{{ fmtInt(record.successful_calls) }}</template>
          <template v-else-if="column.key === 'hit'">
            <span class="nowrap">{{ fmtPercent(rowHitRate(record)) }}</span>
            <div class="cell-sub">{{ fmtInt(record.retrieval_hits) }} 命中 / {{ fmtInt(record.retrieval_attempts) }} 尝试</div>
          </template>
          <template v-else-if="column.key === 'labeled'">
            {{ fmtInt(record.labeled_count) }}
            <div class="cell-sub">正确 {{ fmtInt(record.correct_count) }}</div>
          </template>
          <template v-else-if="column.key === 'accuracy'">{{ fmtPercent(rowAccuracy(record)) }}</template>
          <template v-else-if="column.key === 'cost'">{{ fmtInt(record.cost_tokens) }}</template>
        </template>
      </a-table>
    </a-card>

    <!-- 按机器人统计 -->
    <a-card :bordered="false" class="section">
      <template #title>按机器人统计</template>
      <template #extra>
        <span class="hint">共 {{ byBot.length }} 台机器人</span>
      </template>
      <a-table
        :columns="botColumns"
        :data-source="byBot"
        :loading="loading"
        :pagination="false"
        :locale="{ emptyText: '所选范围内暂无按机器人数据' }"
        :scroll="{ x: 980 }"
        :row-key="botRowKey"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'bot'">
            <div class="bot-cell">
              <span class="bot-name nowrap" :title="botLabel(record)">{{ botLabel(record) }}</span>
              <span v-if="record.bot_id !== undefined && record.bot_id !== null" class="cell-sub">#{{ record.bot_id }}</span>
            </div>
          </template>
          <template v-else-if="column.key === 'calls'">{{ fmtInt(record.calls) }}</template>
          <template v-else-if="column.key === 'successful_calls'">{{ fmtInt(record.successful_calls) }}</template>
          <template v-else-if="column.key === 'retrieval'">
            {{ fmtInt(record.retrieval_hits) }} / {{ fmtInt(record.retrieval_attempts) }}
          </template>
          <template v-else-if="column.key === 'hit'">{{ fmtPercent(rowHitRate(record)) }}</template>
          <template v-else-if="column.key === 'labeled'">
            {{ fmtInt(record.labeled_count) }} / {{ fmtInt(record.correct_count) }}
          </template>
          <template v-else-if="column.key === 'accuracy'">{{ fmtPercent(rowAccuracy(record)) }}</template>
          <template v-else-if="column.key === 'cost'">{{ fmtInt(record.cost_tokens) }}</template>
        </template>
      </a-table>
    </a-card>

    <!-- 最近问答 -->
    <a-card :bordered="false" class="section">
      <template #title>最近问答</template>
      <template #extra>
        <span class="hint">最近 {{ recent.length }} 条 · 可快速标正确 / 错误，用于计算准确率</span>
      </template>
      <a-table
        :columns="recentColumns"
        :data-source="recent"
        :loading="loading"
        :pagination="false"
        :locale="{ emptyText: '所选范围内暂无问答记录' }"
        :scroll="{ x: 1420 }"
        :row-key="recentRowKey"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'created_at'">
            <span class="nowrap">{{ fmtTime(record.created_at) }}</span>
          </template>
          <template v-else-if="column.key === 'bot'">
            <span class="nowrap" :title="botLabel(record)">{{ botLabel(record) }}</span>
          </template>
          <template v-else-if="column.key === 'question'">
            <span class="clamp" :title="record.question || ''">{{ record.question || '—' }}</span>
          </template>
          <template v-else-if="column.key === 'answer'">
            <a-tag v-if="record.ok === false" color="red">失败</a-tag>
            <span class="clamp" :title="record.ok === false ? (record.error || '') : (record.answer || '')">
              {{ record.ok === false ? (record.error || '调用失败') : (record.answer || '—') }}
            </span>
          </template>
          <template v-else-if="column.key === 'kb'">
            <a-tag :color="kbModeColor(record.kb_mode)">{{ kbModeText(record.kb_mode) }}</a-tag>
            <div class="cell-sub">
              <template v-if="record.kb_mode && record.kb_mode !== 'off'">
                {{ record.kb_hit ? `命中 ${fmtInt(record.kb_chunks)} 块` : '未命中' }}
                <template v-if="record.rerank_used"> · 已重排</template>
                <template v-if="record.retrieval_ms !== undefined && record.retrieval_ms !== null"> · {{ fmtInt(record.retrieval_ms) }} ms</template>
              </template>
              <template v-else>未启用知识库</template>
            </div>
          </template>
          <template v-else-if="column.key === 'sources'">
            <template v-if="citationCount(record) > 0">
              <span>{{ citationCount(record) }} 条</span>
              <div v-if="hasUncitedIn(record)" class="cell-warn">有来源未标注</div>
              <div v-else class="cell-ok">已标注来源</div>
            </template>
            <span v-else class="muted">—</span>
          </template>
          <template v-else-if="column.key === 'feedback'">
            <a-tag v-if="record.feedback && record.feedback.label === 'correct'" color="green">正确</a-tag>
            <a-tag v-else-if="record.feedback && record.feedback.label === 'incorrect'" color="red">错误</a-tag>
            <a-tag v-else>未标注</a-tag>
            <a-tooltip v-if="record.feedback && record.feedback.note" :title="record.feedback.note">
              <div class="cell-sub">备注：{{ record.feedback.note }}</div>
            </a-tooltip>
          </template>
          <template v-else-if="column.key === 'action'">
            <div class="row-actions">
              <a-button type="link" size="small" @click="openDetail(record)">详情</a-button>
              <a-button
                size="small"
                type="text"
                :loading="isBusy(record, 'correct')"
                :disabled="!!feedbackBusy && !isBusy(record, 'correct')"
                @click="quickFeedback(record, 'correct')"
              >
                正确
              </a-button>
              <a-button
                size="small"
                type="text"
                :loading="isBusy(record, 'incorrect')"
                :disabled="!!feedbackBusy && !isBusy(record, 'incorrect')"
                @click="quickFeedback(record, 'incorrect')"
              >
                错误
              </a-button>
              <a-button
                v-if="record.feedback"
                size="small"
                type="text"
                danger
                :loading="isBusy(record, 'clear')"
                :disabled="!!feedbackBusy && !isBusy(record, 'clear')"
                @click="clearFeedback(record)"
              >
                清除
              </a-button>
            </div>
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- 问答详情弹窗 -->
    <a-modal v-model:open="detailOpen" :title="detailTitle" width="880px" :footer="null" centered>
      <template v-if="detailRecord">
        <a-alert
          v-if="detailRecord.ok === false"
          type="error"
          show-icon
          class="modal-alert"
          message="这次调用失败了"
          :description="detailRecord.error || '上游模型没有返回有效结果'"
        />

        <a-descriptions bordered size="small" :column="2" class="detail-desc">
          <a-descriptions-item label="时间">{{ fmtTime(detailRecord.created_at) }}</a-descriptions-item>
          <a-descriptions-item label="机器人">{{ botLabel(detailRecord) }}</a-descriptions-item>
          <a-descriptions-item label="模型">{{ detailRecord.model_code || '默认模型' }}</a-descriptions-item>
          <a-descriptions-item label="状态">
            <a-tag :color="detailRecord.ok === false ? 'red' : 'green'">
              {{ detailRecord.ok === false ? '失败' : '成功' }}
            </a-tag>
          </a-descriptions-item>
          <a-descriptions-item label="知识库" :span="2">
            <a-tag :color="kbModeColor(detailRecord.kb_mode)">{{ kbModeText(detailRecord.kb_mode) }}</a-tag>
            <span v-if="detailKbSummary" class="muted">{{ detailKbSummary }}</span>
          </a-descriptions-item>
          <a-descriptions-item label="检索耗时">
            {{ detailRecord.retrieval_ms !== undefined && detailRecord.retrieval_ms !== null ? `${fmtInt(detailRecord.retrieval_ms)} ms` : '—' }}
          </a-descriptions-item>
          <a-descriptions-item label="输入 / 输出 token">
            {{ fmtInt(detailRecord.tokens_in) }} / {{ fmtInt(detailRecord.tokens_out) }}
          </a-descriptions-item>
          <a-descriptions-item label="折合消耗">{{ fmtInt(detailRecord.cost_tokens) }} token</a-descriptions-item>
          <a-descriptions-item label="日志 ID">{{ detailRecord.id !== undefined && detailRecord.id !== null ? detailRecord.id : '—' }}</a-descriptions-item>
        </a-descriptions>

        <div class="detail-block">
          <div class="detail-label">用户提问</div>
          <pre class="detail-text">{{ detailRecord.question || '（空）' }}</pre>
        </div>
        <div class="detail-block">
          <div class="detail-label">AI 回答</div>
          <pre class="detail-text detail-answer">{{ detailRecord.answer || (detailRecord.ok === false ? '（调用失败，无回答）' : '（空）') }}</pre>
        </div>

        <div class="detail-block">
          <div class="detail-label">参考来源（{{ detailCitations.length }} 条）</div>
          <template v-if="detailCitations.length">
            <a-alert
              v-if="detailHasUncited"
              type="warning"
              show-icon
              class="modal-alert"
              :message="detailCitedCount > 0 ? '有来源未在答案正文中标注' : '模型没有在答案正文中标注来源'"
              :description="detailCitedCount > 0
                ? '标为「未在答案中标注」的来源是本次提供给模型的资料，但正文没有直接引用它们，请核对原文后再采信。'
                : '以下来源是本次提供给模型的资料，但答案正文里没有出现对应的来源编号 [S1]；它们只代表「模型当时看到了什么」，不代表答案一定依据了这些内容。'"
            />
            <div v-else class="cite-ok-line">
              <CheckCircleOutlined />
              {{ detailCitations.length }} 条来源均已在答案正文中标注
            </div>
            <div class="detail-cites">
              <div
                v-for="(c, i) in detailCitations"
                :key="c.source_id || c.chunk_id || c.faq_id || i"
                class="cite-card"
                :class="{ 'is-uncited': !c.cited }"
              >
                <div class="cite-card-head">
                  <a-tag v-if="c.source_id" color="blue" :bordered="false" class="cite-id">{{ c.source_id }}</a-tag>
                  <FileTextOutlined class="cite-icon" />
                  <span class="cite-file" :title="c.filename || ''">{{ c.filename || '未知文件' }}</span>
                </div>
                <div class="cite-tags">
                  <a-tag color="default" :bordered="false">{{ citeLocation(c) }}</a-tag>
                  <a-tag v-if="c.kind === 'faq'" color="purple" :bordered="false">FAQ</a-tag>
                  <a-tag :color="c.cited ? 'green' : 'orange'" :bordered="false">
                    {{ c.cited ? '答案内已标注' : '未在答案中标注' }}
                  </a-tag>
                </div>
                <div class="cite-quote">摘录：{{ c.quote || '暂无摘录' }}</div>
              </div>
            </div>
          </template>
          <div v-else class="muted">这次回答没有记录到来源（可能是未启用知识库、未命中或旧日志）。</div>
        </div>

        <div class="feedback-box">
          <div class="feedback-head">
            <span class="detail-label">人工复核</span>
            <template v-if="detailRecord.feedback">
              <a-tag :color="detailRecord.feedback.label === 'correct' ? 'green' : 'red'">
                {{ detailRecord.feedback.label === 'correct' ? '已标为正确' : '已标为错误' }}
              </a-tag>
              <span v-if="detailRecord.feedback.updated_at" class="muted">
                更新于 {{ fmtTime(detailRecord.feedback.updated_at) }}
              </span>
            </template>
            <a-tag v-else>未标注</a-tag>
          </div>
          <a-textarea
            v-model:value="detailNote"
            :rows="2"
            :maxlength="200"
            show-count
            placeholder="备注（可选）：例如「答案正确但引用错文件」"
          />
          <div class="feedback-actions">
            <a-button
              type="primary"
              :loading="isBusy(detailRecord, 'correct')"
              :disabled="!!feedbackBusy && !isBusy(detailRecord, 'correct')"
              @click="submitDetailFeedback('correct')"
            >
              标为正确
            </a-button>
            <a-button
              danger
              :loading="isBusy(detailRecord, 'incorrect')"
              :disabled="!!feedbackBusy && !isBusy(detailRecord, 'incorrect')"
              @click="submitDetailFeedback('incorrect')"
            >
              标为错误
            </a-button>
            <a-button
              :loading="isBusy(detailRecord, 'clear')"
              :disabled="!detailRecord.feedback || (!!feedbackBusy && !isBusy(detailRecord, 'clear'))"
              @click="clearDetailFeedback"
            >
              清除标注
            </a-button>
            <span class="hint">标注后自动刷新报表；准确率只统计成功且有标注的回答。</span>
          </div>
        </div>
      </template>
      <a-empty v-else description="这条问答记录已不在当前列表中，请刷新后重试" />

      <div class="modal-foot">
        <a-button @click="detailOpen = false">关闭</a-button>
      </div>
    </a-modal>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import {
  CheckCircleOutlined,
  FileTextOutlined,
  InfoCircleOutlined,
  QuestionCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { detailText } from '@/api'
import { aiChatApi, formatTokens } from '@/api/aiChat'
import { botsApi } from '@/api/bots'
import { formatDateTime } from '@/utils/time'

/* ------------------------------ 数字与格式化兜底 ------------------------------ */
// 后端字段可能缺失 / 为 null，所有计算与展示先过一遍 num，避免 NaN 和 undefined 报错
const num = (v, fallback = 0) => {
  if (v === null || v === undefined || v === '') return fallback
  const n = Number(v)
  return Number.isFinite(n) ? n : fallback
}
const bestNumber = (v, fallback = null) => {
  if (v === null || v === undefined || v === '') return fallback
  const n = Number(v)
  return Number.isFinite(n) ? n : fallback
}
const fmtInt = (v) => num(v).toLocaleString('zh-CN')
const fmtPercent = (v, fallback = '—') => {
  if (v === null || v === undefined || v === '') return fallback
  const n = Number(v)
  if (!Number.isFinite(n)) return fallback
  return `${(n * 100).toFixed(1)}%`
}
const fmtAvg = (v) => {
  if (v === null || v === undefined || v === '') return '—'
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return (n >= 100 ? Math.round(n) : Math.round(n * 10) / 10).toLocaleString('zh-CN')
}
const fmtTime = (v) => formatDateTime(v, { seconds: false }) || '—'
//: 比率优先用后端算好的值；字段缺失时用分子/分母兜底（分母为 0 时仍是 null，不伪造 0%）
const ratioOr = (value, numerator, denominator) => {
  const explicit = bestNumber(value, null)
  if (explicit !== null) return explicit
  const den = Number(denominator)
  if (!Number.isFinite(den) || den <= 0) return null
  return num(numerator) / den
}

/* ------------------------------ 页面状态 ------------------------------ */
const loading = ref(false)
const botsLoading = ref(false)
const bots = ref([])
const botId = ref(undefined)
const days = ref(30)
const dayOptions = [
  { label: '近 7 天', value: 7 },
  { label: '近 30 天', value: 30 },
  { label: '近 90 天', value: 90 },
]

//: 始终是对象：后端无数据 / 请求失败时页面按空数据安全渲染
const report = ref({})
const loadError = ref('')
const loadedAt = ref(null)

const detailOpen = ref(false)
const detailId = ref(null)
const detailNote = ref('')
//: 正在提交的标注动作，格式 `${logId}:${action}`；空串表示空闲
const feedbackBusy = ref('')

/* ------------------------------ 列表与派生数据 ------------------------------ */
const byDay = computed(() =>
  (Array.isArray(report.value?.by_day) ? report.value.by_day : []).filter(
    (r) => r && typeof r === 'object'
  )
)
const byBot = computed(() =>
  (Array.isArray(report.value?.by_bot) ? report.value.by_bot : []).filter(
    (r) => r && typeof r === 'object'
  )
)
const recent = computed(() =>
  (Array.isArray(report.value?.recent) ? report.value.recent : []).filter(
    (r) => r && typeof r === 'object'
  )
)

/** 汇总指标：所有字段都有默认值，模板里不会读到 undefined */
const summaryView = computed(() => {
  const raw = report.value && typeof report.value === 'object' ? report.value : {}
  const s = raw.summary && typeof raw.summary === 'object' ? raw.summary : {}
  const calls = num(s.calls)
  const successfulCalls = num(s.successful_calls)
  const costTokens = num(s.cost_tokens)
  const retrievalAttempts = num(s.retrieval_attempts)
  const retrievalHits = num(s.retrieval_hits)
  const labeledCount = num(s.labeled_count)
  const correctCount = num(s.correct_count)
  return {
    calls,
    successfulCalls,
    tokensIn: num(s.tokens_in),
    tokensOut: num(s.tokens_out),
    costTokens,
    // 没有调用 / 没有成功调用时不显示 0 成本，而是显示暂无数据
    avgCostPerCall:
      calls > 0 ? bestNumber(s.avg_cost_per_call, costTokens / calls) : null,
    avgCostPerSuccess:
      successfulCalls > 0
        ? bestNumber(s.avg_cost_per_success, costTokens / successfulCalls)
        : null,
    retrievalAttempts,
    retrievalHits,
    hitRate:
      retrievalAttempts > 0
        ? ratioOr(s.hit_rate, retrievalHits, retrievalAttempts)
        : null,
    fullInjectionCalls: num(s.full_injection_calls),
    kbCalls: num(s.kb_calls),
    rerankCalls: num(s.rerank_calls),
    labeledCount,
    correctCount,
    accuracyRate:
      labeledCount > 0 ? ratioOr(s.accuracy_rate, correctCount, labeledCount) : null,
    labelCoverage:
      successfulCalls > 0
        ? ratioOr(s.label_coverage, labeledCount, successfulCalls)
        : null,
    citationCoverage: bestNumber(s.citation_coverage, null),
  }
})

/* ------------------------------ 表格列 ------------------------------ */
const dayColumns = [
  { title: '日期（UTC）', key: 'date', width: 130 },
  { title: '调用次数', key: 'calls', width: 100, align: 'right' },
  { title: '成功次数', key: 'successful_calls', width: 100, align: 'right' },
  { title: '知识库命中率', key: 'hit', width: 190 },
  { title: '已标注 / 正确', key: 'labeled', width: 120 },
  { title: '回答准确率', key: 'accuracy', width: 110 },
  { title: '折合消耗 token', key: 'cost', width: 140, align: 'right' },
]

const botColumns = [
  { title: '机器人', key: 'bot', width: 210 },
  { title: '调用', key: 'calls', width: 90, align: 'right' },
  { title: '成功', key: 'successful_calls', width: 90, align: 'right' },
  { title: '命中 / 检索尝试', key: 'retrieval', width: 150 },
  { title: '知识库命中率', key: 'hit', width: 130 },
  { title: '标注 / 正确', key: 'labeled', width: 110 },
  { title: '回答准确率', key: 'accuracy', width: 110 },
  { title: '折合消耗 token', key: 'cost', width: 140, align: 'right' },
]

const recentColumns = [
  { title: '时间', key: 'created_at', width: 150 },
  { title: '机器人', key: 'bot', width: 130 },
  { title: '提问', key: 'question', width: 210 },
  { title: '回答', key: 'answer', width: 280 },
  { title: '知识库', key: 'kb', width: 160 },
  { title: '来源', key: 'sources', width: 130 },
  { title: '标注', key: 'feedback', width: 110 },
  { title: '操作', key: 'action', width: 230, fixed: 'right' },
]

/* ------------------------------ 行数据取值（容错） ------------------------------ */
// rowKey 只用记录自身的稳定字段（不依赖已废弃的 index 参数）
const dayRowKey = (record) => `day-${dayLabel(record)}`
const botRowKey = (record) =>
  `bot-${record?.bot_id ?? record?.id ?? record?.bot_name ?? record?.name ?? 'unknown'}`
const recentRowKey = (record) =>
  `log-${record?.id ?? `${record?.created_at || ''}-${record?.question || ''}`}`

function dayLabel(record) {
  if (!record) return '—'
  return record.date || record.day || record.dt || record.created_at || '—'
}
const rowHitRate = (record) => {
  if (!record) return null
  const attempts = num(record.retrieval_attempts)
  if (attempts <= 0) return null
  return ratioOr(record.hit_rate, record.retrieval_hits, attempts)
}
const rowAccuracy = (record) => {
  if (!record) return null
  const labeled = num(record.labeled_count)
  if (labeled <= 0) return null
  return ratioOr(record.accuracy_rate, record.correct_count, labeled)
}

const botOptionLabel = (b) =>
  b?.remark || b?.bot_name || b?.bot_appid || (b?.id !== undefined ? `机器人 #${b.id}` : '机器人')
const botLabel = (record) => {
  if (!record) return '—'
  return (
    record.bot_name ||
    record.name ||
    (record.bot_id !== undefined && record.bot_id !== null ? `机器人 #${record.bot_id}` : '—')
  )
}

/* ------------------------------ 知识库模式与来源 ------------------------------ */
const KB_MODE_LABELS = {
  off: '未启用',
  full: '全量拼接',
  retrieval: '混合检索',
  fallback_full: '检索未命中 → 全量',
  miss: '检索未命中',
}
const kbModeText = (mode) => KB_MODE_LABELS[mode] || (mode ? String(mode) : '—')
const kbModeColor = (mode) =>
  ({ retrieval: 'green', full: 'blue', fallback_full: 'gold', miss: 'orange', off: 'default' }[mode] ||
  'default')

/** 来源数组容错：缺失 / null / 字符串 JSON 都转成对象数组 */
function citationsOf(record) {
  if (!record) return []
  let list = record.citations
  if (typeof list === 'string') {
    try {
      list = JSON.parse(list)
    } catch (e) {
      list = []
    }
  }
  return Array.isArray(list) ? list.filter((c) => c && typeof c === 'object') : []
}
const citationCount = (record) => citationsOf(record).length
const hasUncitedIn = (record) => citationsOf(record).some((c) => !c.cited)

/** 来源位置：全文 / 第 N 段 / FAQ 对应段落未知 */
function citeLocation(c) {
  if (!c) return ''
  if (c.kind === 'full') return '全文'
  const paragraph = num(c.paragraph)
  if (paragraph > 0) return `第 ${paragraph} 段`
  if (c.kind === 'faq') return 'FAQ'
  return '段落未知'
}

/* ------------------------------ 加载报表与机器人 ------------------------------ */
const loadedAtText = computed(() => formatDateTime(loadedAt.value, { seconds: true }) || '')

async function loadBots() {
  botsLoading.value = true
  try {
    const resp = await botsApi.list()
    const list = resp?.data?.bots
    bots.value = Array.isArray(list) ? list.filter((b) => b && typeof b === 'object') : []
  } catch (e) {
    bots.value = []
  } finally {
    botsLoading.value = false
  }
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const params = { days: num(days.value, 30) || 30, recent_limit: 20 }
    if (botId.value !== undefined && botId.value !== null && botId.value !== '') {
      params.bot_id = botId.value
    }
    const resp = await aiChatApi.knowledgeReport(params)
    const body = resp?.data
    // 兼容两种返回形态：直接返回 report，或包一层 { report: {...} }
    let r = null
    if (body && typeof body === 'object') {
      r = body.report && typeof body.report === 'object' ? body.report : body
    }
    report.value = r && typeof r === 'object' ? r : {}
  } catch (error) {
    report.value = {}
    loadError.value =
      detailText(error?.response?.data?.detail) || '报表加载失败，请确认后端服务可用后重试'
  } finally {
    loading.value = false
    loadedAt.value = new Date()
  }
}

function refresh() {
  loadBots()
  load()
}

/* ------------------------------ 最近问答与标注 ------------------------------ */
const detailRecord = computed(() => {
  if (detailId.value === null || detailId.value === undefined) return null
  return recent.value.find((r) => r && r.id === detailId.value) || null
})
const detailTitle = computed(() => {
  const r = detailRecord.value
  return r && (r.bot_name || r.bot_id) ? `问答详情 · ${botLabel(r)}` : '问答详情'
})
const detailCitations = computed(() => citationsOf(detailRecord.value))
const detailCitedCount = computed(() => detailCitations.value.filter((c) => c && c.cited).length)
const detailHasUncited = computed(
  () => detailCitations.value.length > 0 && detailCitedCount.value < detailCitations.value.length
)
const detailKbSummary = computed(() => {
  const r = detailRecord.value
  if (!r) return ''
  if (r.kb_mode === 'off' || !r.kb_mode) return ''
  const parts = []
  if (r.kb_hit) parts.push(`命中 ${num(r.kb_chunks)} 块`)
  else parts.push('未命中')
  if (r.rerank_used) parts.push('已重排')
  return '· ' + parts.join(' · ')
})

const isBusy = (record, action) =>
  !!record && feedbackBusy.value === `${record.id}:${action}`

function openDetail(record) {
  if (!record) return
  detailId.value = record.id ?? null
  detailNote.value = record.feedback?.note || ''
  detailOpen.value = true
}

/** 标注（可带备注）：POST 后刷新报表，弹窗里的记录按 id 自动换成最新数据 */
async function markFeedback(record, label, note) {
  if (!record || record.id === undefined || record.id === null) {
    message.warning('这条问答缺少日志 ID，暂时无法标注')
    return
  }
  if (label !== 'correct' && label !== 'incorrect') return
  if (feedbackBusy.value) return
  feedbackBusy.value = `${record.id}:${label}`
  try {
    await aiChatApi.setAnswerFeedback(record.id, label, note)
    message.success(label === 'correct' ? '已标为正确' : '已标为错误')
    await load()
  } catch (error) {
    message.error(detailText(error?.response?.data?.detail) || '标注失败，请稍后重试')
  } finally {
    feedbackBusy.value = ''
  }
}

async function clearFeedback(record) {
  if (!record || record.id === undefined || record.id === null) {
    message.warning('这条问答缺少日志 ID，暂时无法清除标注')
    return
  }
  if (feedbackBusy.value) return
  feedbackBusy.value = `${record.id}:clear`
  try {
    await aiChatApi.clearAnswerFeedback(record.id)
    message.success('已清除标注')
    await load()
  } catch (error) {
    message.error(detailText(error?.response?.data?.detail) || '清除标注失败，请稍后重试')
  } finally {
    feedbackBusy.value = ''
  }
}

/** 列表里的快速标注：保留已有备注，避免改标签时把备注弄丢 */
function quickFeedback(record, label) {
  markFeedback(record, label, record?.feedback?.note || undefined)
}
function submitDetailFeedback(label) {
  const r = detailRecord.value
  if (!r) return
  const note = (detailNote.value || '').trim()
  markFeedback(r, label, note || undefined)
}
function clearDetailFeedback() {
  const r = detailRecord.value
  if (!r) return
  clearFeedback(r)
}

onMounted(() => {
  loadBots()
  load()
})
</script>

<style scoped>
.kb-report {
  max-width: 1320px;
}
.section {
  margin-bottom: 16px;
  border-radius: 16px;
}
.section-gap {
  margin-bottom: 16px;
  border-radius: 12px;
}
.filter-card :deep(.ant-card-body) {
  padding: 14px 18px;
}
.filter-row {
  display: flex;
  align-items: center;
  gap: 12px 18px;
  flex-wrap: wrap;
}
.filter-item {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.filter-label {
  font-size: 13px;
  color: var(--brand-text-secondary);
  white-space: nowrap;
}
.filter-spacer {
  flex: 1;
}
.hint {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.muted {
  color: var(--brand-text-secondary);
}
.metric-row {
  margin-bottom: 0;
}
.metric-col {
  margin-bottom: 12px;
}
.metric-card {
  border-radius: 16px;
  height: 100%;
}
.metric-card :deep(.ant-card-body) {
  padding: 16px 18px;
  height: 100%;
  display: flex;
  flex-direction: column;
}
.metric-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.metric-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--brand-text-secondary);
}
.metric-info {
  font-size: 13px;
  color: var(--brand-text-tertiary);
  cursor: help;
}
.metric-value {
  margin-top: 8px;
  font-size: 27px;
  font-weight: 800;
  letter-spacing: -0.03em;
  line-height: 1.2;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
  word-break: break-all;
}
.metric-value.is-empty {
  font-size: 20px;
  letter-spacing: 0;
  color: var(--brand-text-tertiary);
  padding: 4px 0 3px;
}
.metric-sub {
  margin-top: 8px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--brand-text-secondary);
}
.metric-extra {
  margin-top: 2px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--brand-text-tertiary);
}
.metric-def {
  margin-top: auto;
  padding-top: 10px;
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--brand-text-tertiary);
  border-top: 1px dashed #edf1f7;
}
.report-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 2px 2px 16px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--brand-text-secondary);
}
.report-note :deep(.anticon) {
  margin-top: 3px;
  color: #146bff;
  flex-shrink: 0;
}
.nowrap {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.clamp {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
  line-height: 1.6;
}
.cell-sub {
  margin-top: 2px;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--brand-text-tertiary);
}
.cell-warn {
  margin-top: 2px;
  font-size: 11.5px;
  color: #b45309;
}
.cell-ok {
  margin-top: 2px;
  font-size: 11.5px;
  color: #059669;
}
.bot-cell {
  min-width: 0;
}
.bot-name {
  font-weight: 600;
}
.kb-report :deep(.ant-table-thead > tr > th) {
  white-space: nowrap;
}
.kb-report :deep(.ant-table-tbody > tr > td) {
  vertical-align: top;
}
.row-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-wrap: wrap;
}
.row-actions :deep(.ant-btn) {
  padding-inline: 5px;
}
/* ---------------- 弹窗 ---------------- */
.modal-alert {
  margin-bottom: 12px;
  border-radius: 10px;
}
.detail-desc {
  margin-bottom: 12px;
}
.detail-block {
  margin-bottom: 12px;
}
.detail-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--brand-text-secondary);
  margin-bottom: 4px;
}
.detail-text {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f6f8fb;
  border: 1px solid #edf1f7;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 13px;
  line-height: 1.65;
  max-height: 260px;
  overflow: auto;
  font-family: inherit;
}
.detail-answer {
  background: #f7fbff;
  border-color: #dceaff;
}
.cite-ok-line {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: #059669;
  margin-bottom: 8px;
}
.detail-cites {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 10px;
}
.cite-card {
  min-width: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: #ffffff;
  border: 1px solid #e8edf5;
}
.cite-card.is-uncited {
  border-color: #ffe0b8;
  background: #fffbf5;
}
.cite-card-head {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.cite-id {
  margin-inline-end: 0;
  flex-shrink: 0;
  font-weight: 700;
}
.cite-icon {
  color: var(--brand-text-secondary);
  flex-shrink: 0;
}
.cite-file {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cite-tags {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  margin: 6px 0;
}
.cite-tags :deep(.ant-tag) {
  margin-inline-end: 0;
  font-size: 11.5px;
  line-height: 18px;
}
.cite-quote {
  font-size: 12px;
  line-height: 1.65;
  color: var(--brand-text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}
.feedback-box {
  padding: 12px 14px;
  border-radius: 12px;
  background: #fbfcfe;
  border: 1px solid #edf1f7;
}
.feedback-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.feedback-head .detail-label {
  margin-bottom: 0;
}
.feedback-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 10px;
}
.feedback-actions .hint {
  flex: 1 1 220px;
}
.modal-foot {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
@media (max-width: 768px) {
  .filter-item {
    width: 100%;
  }
  .filter-item :deep(.ant-select) {
    flex: 1;
    min-width: 0;
  }
  .filter-spacer {
    display: none;
  }
}
</style>
