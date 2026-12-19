<template>
  <div class="bot-ai">
    <PageHeader
      title="AI 对话"
      subtitle="打开开关后，群里 @ 机器人、或私聊它，就会用 TokenDance 模型自动回复；由你的 TokenDance 账户按量计费，不扣 QBot AI 额度与消息套餐"
    />

    <a-spin :spinning="loading">
      <a-alert
        v-if="!tdStatus.connected"
        type="warning"
        show-icon
        class="credit-alert"
        message="尚未连接 TokenDance 账号"
        description="机器人 AI 已改为使用你自己的 TokenDance 账户按量计费；旧 QBot AI 额度包已停售。请先连接 TokenDance，再回来保存/试跑。"
      >
        <template #action>
          <a-button size="small" type="primary" @click="goTokenDance">连接 TokenDance</a-button>
        </template>
      </a-alert>
      <a-alert
        v-else-if="tdStatus.recovery_action"
        :type="tdStatus.recovery_action === 'top_up_balance' ? 'warning' : 'error'"
        show-icon
        class="credit-alert"
        :message="tdStatus.recovery_message || 'TokenDance 授权需要处理'"
      >
        <template #action>
          <a-button
            size="small"
            type="primary"
            @click="tdStatus.recovery_action === 'top_up_balance' ? openTopupFromStatus() : goTokenDance()"
          >
            {{ tdStatus.recovery_action === 'top_up_balance' ? '去充值' : '去处理' }}
          </a-button>
        </template>
      </a-alert>

      <a-card :bordered="false" class="section">
        <div class="balance-row">
          <div>
            <div class="balance-label">AI 服务</div>
            <div class="td-service-line">
              <span class="td-service-name">TokenDance</span>
              <a-tag v-if="tdStatus.connected" :color="tdStatus.recovery_action ? 'orange' : 'green'">
                {{ tdStatus.recovery_action ? '需处理' : '已连接' }}
              </a-tag>
              <a-tag v-else color="default">未连接</a-tag>
              <span class="hint">
                {{ tdStatus.connected
                  ? `已授权 Key ${tdStatus.key_hint || ''} · 按你的 TokenDance 账户用量计费`
                  : '旧 QBot AI 额度包已停用，无需再购买额度' }}
              </span>
            </div>
          </div>
          <a-space>
            <a-button @click="goTokenDance">{{ tdStatus.connected ? '管理 TokenDance 连接' : '连接 TokenDance' }}</a-button>
          </a-space>
        </div>
      </a-card>

      <a-card :bordered="false" class="section">
        <a-form layout="vertical" :model="form">
          <a-form-item label="启用 AI 对话">
            <a-switch v-model:checked="form.enabled" />
            <span class="hint">
              开启后优先级高于插件。如果你已经装了聊天类插件，建议先卸载，否则会重复消耗 TokenDance 用量。
            </span>
          </a-form-item>

          <a-form-item label="TokenDance 模型">
            <a-select
              v-model:value="form.model_code"
              placeholder="选择 TokenDance 模型"
              style="max-width: 360px"
              show-search
              :loading="tdModelsLoading"
              :disabled="!tdStatus.connected"
              option-filter-prop="label"
            >
              <a-select-option
                v-for="m in tdModels"
                :key="m.id"
                :value="m.id"
                :label="`${m.name} ${m.id}`"
              >
                {{ m.name }} <span class="option-id">（{{ m.id }}）</span>
              </a-select-option>
            </a-select>
            <span class="hint">
              {{ tdStatus.connected
                ? `目录来自 TokenDance ${tdModelsSource === 'live' ? '实时模型列表' : '兜底列表'}，默认 ${tdDefaultModel}；模型调用由你的 TokenDance 账户按量计费。`
                : '请先到「AI 对话」连接 TokenDance；连接后这里会加载可用模型。' }}
            </span>
          </a-form-item>

          <a-form-item label="角色设定">
            <div class="persona-row">
              <a-select
                v-model:value="personaCode"
                placeholder="选个人设模板，一键填充"
                style="width: 280px"
                allow-clear
                @change="applyPersona"
              >
                <a-select-opt-group label="业务场景">
                  <a-select-option
                    v-for="p in businessPersonas"
                    :key="p.code"
                    :value="p.code"
                  >
                    {{ p.icon }} {{ p.name }}
                  </a-select-option>
                </a-select-opt-group>
                <a-select-opt-group label="角色扮演">
                  <a-select-option
                    v-for="p in roleplayPersonas"
                    :key="p.code"
                    :value="p.code"
                  >
                    {{ p.icon }} {{ p.name }}
                  </a-select-option>
                </a-select-opt-group>
              </a-select>
              <span class="hint">{{ personaHint }}</span>
            </div>
            <a-textarea
              v-model:value="form.system_prompt"
              :rows="6"
              placeholder="例：你是「XX平台」的客服助手，回答简洁，先给结论再给步骤；不确定的内容直接说不知道，不要编造。"
            />
          </a-form-item>

          <a-form-item label="知识库">
            <div class="kb-head">
              <a-switch :checked="form.knowledge_enabled" @change="toggleKnowledge" />
              <span :class="['kb-state', form.knowledge_enabled ? 'on' : 'off']">
                {{ form.knowledge_enabled ? '已启用' : '未启用' }}
              </span>
              <span v-if="form.knowledge_enabled" class="kb-mode">
                当前启用 {{ fmtNum(totalChars) }} 字 ·
                {{ totalChars > fullInjectLimit ? '混合检索模式（向量 + 关键词 + FAQ）' : '全量拼接模式' }}
                <template v-if="disabledCount > 0"> · 已停用 {{ disabledCount }} 份</template>
              </span>
            </div>
            <div v-if="!form.knowledge_enabled" class="kb-off-tip">
              未启用时知识库内容<b>不会</b>发给模型，不产生额外消耗。开启前请确认下方提醒。
            </div>

            <div class="cite-row">
              <div class="cite-switch">
                <a-switch v-model:checked="form.citation_enabled" size="small" />
                <span :class="['cite-label', { off: !form.citation_enabled }]">
                  回答输出参考资料
                </span>
                <span :class="['cite-state', form.citation_enabled ? 'on' : 'off']">
                  {{ form.citation_enabled ? '开启' : '关闭' }}
                </span>
              </div>
              <div class="cite-hint">
                <template v-if="form.citation_enabled">
                  答案会保留 <code>[S1]</code> 这类来源编号，并在末尾附「参考资料：文件名（第 N 段）」；
                  模型漏标时由服务端补列本次提供的资料。
                </template>
                <template v-else>
                  答案不显示来源编号和「参考资料」脚注；知识库检索与回答照常，只是不把来源展示给用户。
                </template>
                <span class="cite-save-hint">修改后点「保存配置」生效。</span>
              </div>
            </div>

            <a-upload
              :custom-request="uploadFile"
              :show-upload-list="false"
              :accept="acceptTypes"
              :disabled="uploading || !form.knowledge_enabled"
            >
              <a-button :loading="uploading" :disabled="!form.knowledge_enabled">
                <UploadOutlined />
                上传文件
              </a-button>
            </a-upload>
            <span class="hint">支持 {{ acceptLabel }}，单文件 ≤ 5MB</span>

            <div v-if="kbFiles.length" class="kb-list">
              <div v-for="f in kbFiles" :key="f.id" class="kb-item">
                <a-switch
                  :checked="f.enabled !== false"
                  :loading="togglingKbIds.includes(f.id)"
                  size="small"
                  @change="(checked) => toggleKbFile(f, checked)"
                />
                <FileTextOutlined class="kb-icon" />
                <span :class="['kb-name', { 'kb-name-off': f.enabled === false }]" :title="f.filename">
                  {{ f.filename }}
                </span>
                <span v-if="f.enabled === false" class="kb-off-tag">已停用</span>
                <span class="kb-meta">{{ fmtNum(f.chars) }} 字</span>
                <a class="kb-del" @click="removeKb(f)">删除</a>
              </div>
              <div class="kb-total">
                共 {{ kbFiles.length }} 个文件 · 启用 {{ fmtNum(totalChars) }} 字
                <template v-if="disabledCount > 0">
                  · 已停用 {{ disabledCount }} 份（立即不参与检索，重新启用无需重建）
                </template>
              </div>
            </div>
            <div v-else-if="!kbLoading" class="kb-empty">还没有上传文件</div>
          </a-form-item>

          <a-form-item label="补充说明（可选）">
            <a-textarea
              v-model:value="form.knowledge"
              :rows="4"
              placeholder="手写几条临时说明，会排在文件内容前面。比如「营业时间 9:00-18:00」"
            />
            <span class="hint">文件里的内容是主体，这里只放零散补充</span>
          </a-form-item>

          <a-row :gutter="16">
            <a-col :xs="24" :md="12">
              <a-form-item label="生效场景">
                <a-checkbox-group v-model:value="sceneList">
                  <a-checkbox value="group">群聊</a-checkbox>
                  <a-checkbox value="c2c">私聊</a-checkbox>
                </a-checkbox-group>
              </a-form-item>
            </a-col>
            <a-col :xs="24" :md="12">
              <a-form-item label="记忆轮数">
                <a-input-number v-model:value="form.context_turns" :min="0" :max="20" />
                <span class="hint">0 表示不记上下文，每次都是新对话。</span>
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item label="私聊流式输出">
            <a-switch
              :checked="form.stream_mode !== 'off'"
              @change="(v) => (form.stream_mode = v ? 'auto' : 'off')"
            />
            <div class="hint block-hint">
              打开后，<b>单聊</b>用官方 <code>/v2/users/{openid}/stream_messages</code>
              逐字刷新；<b>群聊始终一次性发送</b>——官方群消息接口明确不支持流式参数。
              流式是一整条消息多个分片，消息额度仍按 1 条计。
            </div>
          </a-form-item>

          <a-row :gutter="16">
            <a-col :xs="24" :md="8">
              <a-form-item label="单次回复上限">
                <a-input-number v-model:value="form.max_tokens" :min="64" :max="4000" :step="64" />
                <span class="hint">越大越啰嗦，也越贵。</span>
              </a-form-item>
            </a-col>
            <a-col :xs="24" :md="8">
              <a-form-item label="随机性">
                <a-slider v-model:value="form.temperature" :min="0" :max="2" :step="0.1" />
                <span class="hint">{{ form.temperature }} · 客服建议 0.3–0.7</span>
              </a-form-item>
            </a-col>
            <a-col :xs="24" :md="8">
              <a-form-item label="输入截断">
                <a-input-number v-model:value="form.max_input_chars" :min="10" :max="4000" />
                <span class="hint">超长消息只取前这么多字，防止一条烧掉几万 token。</span>
              </a-form-item>
            </a-col>
          </a-row>

          <a-divider orientation="left">限额</a-divider>

          <a-row :gutter="16">
            <a-col :xs="24" :md="8">
              <a-form-item label="单用户每天上限">
                <a-input-number v-model:value="form.per_user_daily" :min="0" :max="10000" />
                <span class="hint">0 为不限。</span>
              </a-form-item>
            </a-col>
            <a-col :xs="24" :md="8">
              <a-form-item label="每分钟上限">
                <a-input-number v-model:value="form.per_bot_minute" :min="0" :max="600" />
                <span class="hint">整台机器人的频控，0 为不限。</span>
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item label="话题边界">
            <div class="policy-box">
              <div class="policy-title">
                <SafetyCertificateOutlined />
                已内置敏感话题保护（平台统一，不可关闭）
              </div>
              <div class="policy-body">
                成本、毛利、利润、进货价、底价、内部决策、商业机密、其他客户信息、员工薪资、服务器配置、数据库、密钥、源码
                —— 问到这些时，AI 统一回答「这块不方便对外说明，具体可以联系客服了解」，
                <b>即使知识库里有这些内容也不会念出来</b>。
              </div>
            </div>
          </a-form-item>

          <a-divider orientation="left">兜底话术</a-divider>

          <a-form-item label="每日上限话术">
            <a-input v-model:value="form.fallback" placeholder="今天的对话次数用完啦，明天再来找我吧。" />
          </a-form-item>
          <a-form-item label="上游故障话术">
            <a-input v-model:value="form.error_text" placeholder="AI 暂时不可用，稍等一下再试。" />
          </a-form-item>
          <a-form-item label="内容拦截话术">
            <a-input
              v-model:value="form.blocked_text"
              placeholder="抱歉，这个问题的回答里有不合适的内容，换个问法我再试试。"
            />
            <span class="hint">
              AI 回复命中「平台敏感词」或「机器人屏蔽词」时，发这句话替代原内容；留空用平台默认
            </span>
          </a-form-item>
          <a-form-item label="开场白（可选）">
            <a-input v-model:value="form.greeting" placeholder="每次新对话开头加一句，只在第一轮出现。" />
          </a-form-item>

          <a-space>
            <a-button type="primary" :loading="saving" @click="save">保存配置</a-button>
            <a-button :disabled="!form.enabled" @click="scrollToTest">去试跑</a-button>
          </a-space>
        </a-form>
      </a-card>

      <a-card :bordered="false" class="section">
        <template #title>
          <span>人工接管通知</span>
          <a-tag v-if="handoff.enabled" color="green" style="margin-left: 8px">已开启</a-tag>
          <a-tag v-else color="default" style="margin-left: 8px">未开启</a-tag>
        </template>
        <template #extra>
          <span class="hint">AI 需要人工或用户要求人工时，通知飞书机器人 / 邮箱，到「会话」页手动回复</span>
        </template>

        <a-alert
          v-if="handoff.enabled"
          type="info"
          show-icon
          class="credit-alert"
          message="人工接管已开启"
          description="用户消息命中关键词时直接转人工（不调用 AI）；AI 判断需要人工时会拦截自动答案，不把 AI 草稿发给用户。通知含用户原问题、AI 草稿和会话直达链接；同一会话 5 分钟内不重复通知。为保证判断准确，开启后单聊的流式回复会改为完整缓冲后一次发出。"
        />

        <a-form layout="vertical">
          <a-form-item label="启用人工接管通知">
            <a-switch v-model:checked="handoffForm.enabled" />
            <span class="hint">至少配置一个通知渠道；关闭时不影响普通 AI 回答</span>
          </a-form-item>

          <a-divider orientation="left">飞书机器人（自定义机器人 Webhook）</a-divider>
          <a-form-item label="Webhook 地址">
            <a-input
              v-model:value="handoffForm.feishu_webhook"
              :placeholder="handoff.feishu_configured ? `已配置 ${handoff.feishu_webhook_hint}；留空保持不变，输入新地址可替换` : 'https://open.feishu.cn/open-apis/bot/v2/hook/...'"
              @change="handoffForm.clear_feishu_webhook = false"
            />
            <span class="hint">
              飞书群 → 设置 → 群机器人 → 添加自定义机器人。只接受飞书 / Lark 官方 HTTPS 地址，加密保存且不回显完整地址。
            </span>
            <a-checkbox
              v-if="handoff.feishu_configured"
              v-model:checked="handoffForm.clear_feishu_webhook"
              style="margin-top: 6px"
            >
              清除已保存的飞书 Webhook
            </a-checkbox>
          </a-form-item>
          <a-form-item label="签名校验密钥（可选）">
            <a-input-password
              v-model:value="handoffForm.feishu_secret"
              :placeholder="handoff.feishu_secret_configured ? '已配置签名密钥；留空保持不变，输入新密钥可替换' : '飞书机器人开启签名校验时填写'"
              @change="handoffForm.clear_feishu_secret = false"
            />
            <span class="hint">与飞书自定义机器人安全设置里的签名密钥一致；加密保存，不回显。</span>
            <a-checkbox
              v-if="handoff.feishu_secret_configured"
              v-model:checked="handoffForm.clear_feishu_secret"
              style="margin-top: 6px"
            >
              清除已保存的签名密钥
            </a-checkbox>
          </a-form-item>

          <a-divider orientation="left">邮件通知</a-divider>
          <a-form-item label="通知邮箱">
            <a-input
              v-model:value="handoffForm.emails"
              placeholder="owner@example.com, ops@example.com（多个用逗号或分号分隔）"
            />
            <span class="hint">
              通过 QBot 平台 SMTP 发信（当前{{ handoff.smtp_configured ? '已配置' : '未配置，邮件渠道暂不可用，可先使用飞书' }}）。
            </span>
          </a-form-item>

          <a-divider orientation="left">触发与接管回复</a-divider>
          <a-form-item label="转人工关键词（可选）">
            <a-textarea
              v-model:value="handoffForm.keywords"
              :rows="2"
              :placeholder="`留空使用内置默认：${handoff.default_keywords}`"
            />
            <span class="hint">逗号 / 分号 / 换行分隔；用户消息包含任一词时跳过 AI 直接通知人工并回复下面的接管话术。</span>
          </a-form-item>
          <a-form-item label="让 AI 判断是否需要人工">
            <a-switch v-model:checked="handoffForm.ai_detect_enabled" />
            <span class="hint">开启后 AI 遇到无法可靠回答、投诉纠纷、退款、账号申诉等问题会输出内部标记，由 QBot 转为人工接管。</span>
          </a-form-item>
          <a-form-item label="接管时回复用户的话术">
            <a-textarea
              v-model:value="handoffForm.reply_text"
              :rows="2"
              :maxlength="500"
              show-count
              :placeholder="handoff.default_reply_text"
            />
          </a-form-item>

          <a-space wrap>
            <a-button type="primary" :loading="handoffSaving" @click="saveHandoff">保存人工接管配置</a-button>
            <a-button
              :loading="handoffTesting"
              :disabled="!handoff.feishu_configured && !handoff.emails"
              @click="testHandoff"
            >
              发送测试通知
            </a-button>
            <span class="hint">测试通知不写会话、不回复用户；请先保存配置再测试。</span>
          </a-space>
        </a-form>
      </a-card>

      <a-card :bordered="false" class="section" ref="testCard">
        <template #title>试跑</template>
        <template #extra>
            <span class="hint">试跑会真实调用 TokenDance 模型并计入你的 TokenDance 账户用量，每分钟最多 5 次</span>
        </template>

        <a-space direction="vertical" style="width: 100%" :size="12">
          <a-textarea
            v-model:value="testInput"
            :rows="3"
            placeholder="输入一句用户可能会问的话，看看机器人会怎么答"
          />
          <a-space>
            <a-button type="primary" :loading="testing" :disabled="streaming" @click="runTest">
              发送测试
            </a-button>
            <a-button :loading="streaming" :disabled="testing" @click="runStreamTest">
              流式试跑
            </a-button>
            <span class="hint">流式只在平台内看效果；QQ 消息发出去就定稿，改不了</span>
          </a-space>

          <div v-if="streamText" class="answer-box">
            {{ streamText }}<span v-if="streaming" class="cursor">▍</span>
          </div>

          <a-descriptions
            v-if="testResult"
            bordered
            size="small"
            :column="2"
            :title="testResult.ok ? '回复成功' : '调用失败'"
          >
            <a-descriptions-item label="耗时">{{ testResult.latency_ms }} ms</a-descriptions-item>
            <a-descriptions-item label="模型">{{ testResult.model || '—' }}</a-descriptions-item>
            <a-descriptions-item label="输入 token">{{ testResult.tokens_in }}</a-descriptions-item>
            <a-descriptions-item label="输出 token">{{ testResult.tokens_out }}</a-descriptions-item>
            <a-descriptions-item v-if="testResult.kb_mode" label="知识库" :span="2">
              {{ kbModeText(testResult.kb_mode) }}
              <template v-if="testResult.kb_mode !== 'off'">
                <span class="hint">{{ kbRunSummary(testResult) }}</span>
              </template>
            </a-descriptions-item>
            <a-descriptions-item label="计费" :span="2">
              <template v-if="testResult.provider === 'platform'">
                {{ testResult.cost_tokens }} token
                <span class="hint">（旧平台路径：正式调用会扣这么多）</span>
              </template>
              <template v-else>
                由你的 TokenDance 账户按量计费
                <span class="hint">不扣 QBot AI 额度；本次实际 usage 见上方输入/输出 token</span>
              </template>
            </a-descriptions-item>
          </a-descriptions>

          <a-alert
            v-if="testResult && testResult.handoff_required"
            type="warning"
            show-icon
            class="handoff-preview-alert"
            :message="testResult.handoff_reason === 'keyword'
              ? `试跑命中转人工关键词「${testResult.handoff_keyword}」：正式调用会跳过 AI，直接通知人工并回复接管话术。`
              : '试跑判断需要人工：正式调用会通知人工并回复接管话术，下面的 AI 草稿不会发给用户。'"
          >
            <template v-if="testResult.handoff_draft" #description>
              AI 草稿（仅供人工参考）：{{ testResult.handoff_draft }}
            </template>
          </a-alert>

          <a-alert
            v-if="testResult && !testResult.ok"
            type="error"
            show-icon
            :message="testResult.error"
          >
            <template v-if="testResult.recovery_action === 'top_up_balance'" #action>
              <a-button size="small" type="primary" @click="openTopupForRetry">充值并重试</a-button>
            </template>
          </a-alert>

          <div v-if="testResult && testResult.ok && !streamText" class="answer-box">
            {{ testResult.answer }}
          </div>

          <!-- 参考来源：非流式与流式 meta 事件共用；meta 先到就先展示 -->
          <div v-if="visibleCitations.length" class="source-block">
            <div class="source-head">
              <span class="source-title">参考来源 · {{ visibleCitations.length }} 条</span>
              <span v-if="hasUncitedSource" class="source-warn">
                <WarningOutlined />
                有来源未在答案正文中标注，请核对原文
              </span>
              <span v-else class="source-ok">
                <CheckCircleOutlined />
                答案内已标注来源
              </span>
            </div>
            <div class="source-grid">
              <div
                v-for="(c, i) in visibleCitations"
                :key="c.source_id || c.chunk_id || c.faq_id || i"
                class="source-card"
                :class="{ 'is-uncited': !c.cited }"
              >
                <div class="source-card-head">
                  <a-tag v-if="c.source_id" color="blue" :bordered="false" class="source-id">
                    {{ c.source_id }}
                  </a-tag>
                  <FileTextOutlined class="source-icon" />
                  <span class="source-file" :title="c.filename || ''">
                    {{ c.filename || '未知文件' }}
                  </span>
                </div>
                <div class="source-tags">
                  <a-tag color="default" :bordered="false">{{ citeLocation(c) }}</a-tag>
                  <a-tag v-if="c.kind === 'faq'" color="purple" :bordered="false">FAQ</a-tag>
                  <a-tag :color="c.cited ? 'green' : 'orange'" :bordered="false">
                    {{ c.cited ? '答案内已标注' : '未在答案中标注' }}
                  </a-tag>
                </div>
                <a-tooltip v-if="c.quote" :title="c.quote" placement="topLeft">
                  <div class="source-quote">摘录：{{ c.quote }}</div>
                </a-tooltip>
                <div v-else class="source-quote source-quote--empty">暂无摘录</div>
              </div>
            </div>
          </div>

          <a-collapse v-if="testResult && testResult.system_prompt">
            <a-collapse-panel key="sys" header="看看实际拼出来的系统提示词">
              <pre class="sys-prompt">{{ testResult.system_prompt }}</pre>
            </a-collapse-panel>
          </a-collapse>
        </a-space>
      </a-card>
      <TokenDanceTopUp v-model:open="topupOpen" @paid="onTopupPaid" />
    </a-spin>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, nextTick, h } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  CheckCircleOutlined,
  FileTextOutlined,
  SafetyCertificateOutlined,
  UploadOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import TokenDanceTopUp from '@/components/TokenDanceTopUp.vue'
import { detailText } from '@/api'
import { useAuthStore } from '@/stores/auth'
import { aiChatApi } from '@/api/aiChat'

const route = useRoute()
const router = useRouter()
// 渲染冒烟（SSR）里没有 router 环境，useRoute() 可能是 undefined，取值要容错
const botId = Number(route?.params?.id || 0)

const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const streaming = ref(false)
const streamText = ref('')
const tdModels = ref([])
const tdModelsLoading = ref(false)
const tdModelsSource = ref('')
const tdDefaultModel = ref('deepseek-v4.1-flash')
const tdStatus = reactive({
  connected: false,
  status: 'disconnected',
  recovery_action: null,
  recovery_message: '',
  key_hint: '',
})
const handoff = reactive({
  enabled: false,
  feishu_configured: false,
  feishu_webhook_hint: '',
  feishu_secret_configured: false,
  emails: '',
  keywords: '',
  default_keywords: '',
  ai_detect_enabled: true,
  reply_text: '',
  default_reply_text: '',
  smtp_configured: false,
})
const handoffForm = reactive({
  enabled: false,
  feishu_webhook: '',
  clear_feishu_webhook: false,
  feishu_secret: '',
  clear_feishu_secret: false,
  emails: '',
  keywords: '',
  ai_detect_enabled: true,
  reply_text: '',
})
const handoffSaving = ref(false)
const handoffTesting = ref(false)
const topupOpen = ref(false)
const topupRetryMode = ref('test')
const testInput = ref('')
const testResult = ref(null)
const testCard = ref(null)
//: 流式试跑的 meta 事件（来源 + 检索元数据），done 时并入 testResult
const streamMeta = ref(null)

// 人设模板
const personas = ref([])
const personaCode = ref(undefined)
const businessPersonas = computed(() =>
  personas.value.filter((p) => (p.category || 'business') === 'business')
)
const roleplayPersonas = computed(() =>
  personas.value.filter((p) => p.category === 'roleplay')
)
const personaHint = computed(() => {
  const p = personas.value.find((x) => x.code === personaCode.value)
  return p ? p.desc : '模板只是起点，选中后可以随便改'
})

// 知识库文件
const kbFiles = ref([])
const kbLoading = ref(false)
const uploading = ref(false)
const totalChars = ref(0)
//: 正在切换启停的文件 id
const togglingKbIds = ref([])
const acceptTypes = '.txt,.md,.markdown,.csv,.json,.yml,.yaml,.pdf,.docx,.xlsx'
const acceptLabel = 'txt / md / csv / json / pdf / docx / xlsx'
//: 和后端 knowledge_rag.FULL_INJECT_LIMIT 保持一致：超过它就走检索
const fullInjectLimit = 8000

/** 数字兜底：空值 / 异常值不显示成 NaN */
const num = (v, fallback = 0) => {
  if (v === null || v === undefined || v === '') return fallback
  const n = Number(v)
  return Number.isFinite(n) ? n : fallback
}
const fmtNum = (v) => num(v).toLocaleString('zh-CN')

/** 已停用（不参与检索）的文件数量 */
const disabledCount = computed(() => kbFiles.value.filter((f) => f.enabled === false).length)

/** 知识库检索模式的中文说明 */
function kbModeText(mode) {
  if (!mode) return ''
  return (
    {
      off: '未启用知识库',
      full: '全量拼接',
      retrieval: '混合检索',
      fallback_full: '检索未命中，已退回全量拼接',
      miss: '检索未命中',
    }[mode] || String(mode)
  )
}

/** 试跑结果里的来源数组（容错：缺失 / 字符串 JSON 都转成数组） */
function citationsOf(result) {
  if (!result) return []
  let list = result.citations
  if (typeof list === 'string') {
    try {
      list = JSON.parse(list)
    } catch (e) {
      list = []
    }
  }
  return Array.isArray(list) ? list.filter((c) => c && typeof c === 'object') : []
}

/** 来源位置：全文 / 第 N 段 / FAQ 对应段落未知 */
function citeLocation(c) {
  if (!c) return ''
  if (c.kind === 'full') return '全文'
  const paragraph = num(c.paragraph)
  if (paragraph > 0) return `第 ${paragraph} 段`
  if (c.kind === 'faq') return 'FAQ'
  return '段落未知'
}

/** 试跑结果中的检索概况：命中块数 / 重排 / 耗时 */
function kbRunSummary(result) {
  if (!result || !result.kb_mode || result.kb_mode === 'off') return ''
  const chunks =
    result.kb_chunks !== undefined && result.kb_chunks !== null
      ? num(result.kb_chunks)
      : citationsOf(result).length
  const parts = [result.kb_hit ? `命中 ${chunks} 块` : '未命中']
  if (result.rerank_used) parts.push('已重排')
  if (result.retrieval_ms !== undefined && result.retrieval_ms !== null) {
    parts.push(`检索 ${fmtNum(result.retrieval_ms)} ms`)
  }
  return '· ' + parts.join(' · ')
}

//: 当前要展示的来源：非流式用 testResult，流式 meta 一到就先用 streamMeta
const visibleCitations = computed(() => {
  if (testResult.value && testResult.value.ok) return citationsOf(testResult.value)
  if (streaming.value && streamMeta.value) return citationsOf(streamMeta.value)
  return []
})
const hasUncitedSource = computed(() => visibleCitations.value.some((c) => !c.cited))

/** 开知识库要花更多 token，必须让人明确点一次同意 */
function toggleKnowledge(checked) {
  if (!checked) {
    form.knowledge_enabled = false
    return
  }

  const chars = totalChars.value
  const modeText =
    chars > fullInjectLimit
      ? `当前资料 ${chars.toLocaleString()} 字，已超过 ${fullInjectLimit.toLocaleString()} 字阈值：` +
        `会走「混合检索（向量 + 关键词 + FAQ）」，每轮只发送命中的几段，消耗相对可控；未配置向量模型时自动降级为关键词召回。`
      : `当前资料 ${chars.toLocaleString()} 字，未超过 ${fullInjectLimit.toLocaleString()} 字阈值：` +
        `会全量拼进提示词，每一轮对话的输入都要多带这么多字。`

  Modal.confirm({
    title: '⚠️ 启用知识库会显著增加 token 消耗',
    width: 500,
    okText: '我已知晓，启用',
    okType: 'danger',
    cancelText: '先不开',
    content: h('div', { style: 'line-height:1.9;font-size:13px' }, [
      h(
        'p',
        { style: 'margin:0 0 10px' },
        '开启后，每一轮对话都会把知识库内容（全量拼接时是全部启用资料，混合检索时是命中的几段）一并发给模型，TokenDance 账户的 token 用量会明显高于不启用知识库。'
      ),
      h('p', { style: 'margin:0 0 10px;color:#f59e0b;font-weight:600' }, modeText),
      h(
        'p',
        { style: 'margin:0;color:#5b6472' },
        '建议：只保留真正会被问到的资料。不用的文件删掉，消耗立刻降下来。'
      ),
    ]),
    onOk: () => {
      form.knowledge_enabled = true
      message.success('已启用知识库，记得点「保存配置」')
    },
  })
}

const form = reactive({
  enabled: false,
  ai_source: 'tokendance',
  model_code: undefined,
  system_prompt: '',
  knowledge: '',
  greeting: '',
  fallback: '',
  error_text: '',
  blocked_text: '',
  scenes: 'group,c2c',
  stream_mode: 'auto',
  knowledge_enabled: false,
  citation_enabled: true,
  context_turns: 6,
  max_tokens: 800,
  temperature: 0.7,
  per_user_daily: 100,
  per_bot_minute: 20,
  max_input_chars: 500,
})

const sceneList = computed({
  get: () => (form.scenes || '').split(',').filter(Boolean),
  set: (value) => {
    form.scenes = (value || []).join(',')
  },
})

function applyHandoffStatus(data) {
  const d = data || {}
  Object.assign(handoff, {
    enabled: !!d.enabled,
    feishu_configured: !!d.feishu_configured,
    feishu_webhook_hint: d.feishu_webhook_hint || '',
    feishu_secret_configured: !!d.feishu_secret_configured,
    emails: d.emails || '',
    keywords: d.keywords || '',
    default_keywords: d.default_keywords || '',
    ai_detect_enabled: d.ai_detect_enabled !== false,
    reply_text: d.reply_text || '',
    default_reply_text: d.default_reply_text || '',
    smtp_configured: !!d.smtp_configured,
  })
  Object.assign(handoffForm, {
    enabled: !!d.enabled,
    feishu_webhook: '',
    clear_feishu_webhook: false,
    feishu_secret: '',
    clear_feishu_secret: false,
    emails: d.emails || '',
    keywords: d.keywords || '',
    ai_detect_enabled: d.ai_detect_enabled !== false,
    reply_text: d.reply_text || d.default_reply_text || '',
  })
}

async function saveHandoff() {
  if (handoffSaving.value) return
  handoffSaving.value = true
  try {
    const webhook = (handoffForm.feishu_webhook || '').trim()
    const secret = (handoffForm.feishu_secret || '').trim()
    const resp = await aiChatApi.saveHandoff(botId, {
      enabled: handoffForm.enabled,
      // 留空表示保留已保存的密文；清除需要显式勾选
      feishu_webhook: webhook || null,
      clear_feishu_webhook: !!handoffForm.clear_feishu_webhook,
      feishu_secret: secret || null,
      clear_feishu_secret: !!handoffForm.clear_feishu_secret,
      emails: handoffForm.emails || '',
      keywords: handoffForm.keywords || '',
      ai_detect_enabled: handoffForm.ai_detect_enabled !== false,
      reply_text: handoffForm.reply_text || '',
    })
    applyHandoffStatus(resp?.data)
    message.success(handoff.enabled ? '人工接管配置已保存并启用' : '人工接管配置已保存')
  } catch (e) {
    message.error(detailText(e?.response?.data?.detail) || e?.message || '保存人工接管配置失败')
  } finally {
    handoffSaving.value = false
  }
}

const handoffChannelLabel = (channel) => (channel === 'feishu' ? '飞书' : channel === 'email' ? '邮件' : channel)

async function testHandoff() {
  if (handoffTesting.value) return
  handoffTesting.value = true
  try {
    const resp = await aiChatApi.testHandoff(botId)
    const results = Array.isArray(resp?.data?.results) ? resp.data.results : []
    const summary = results
      .map((r) => `${handoffChannelLabel(r.channel)}：${r.ok ? '成功' : r.message || '失败'}`)
      .join('；')
    if (resp?.data?.ok) message.success(`测试通知已发送（${summary || '全部成功'}）`)
    else message.error(`测试通知未全部成功（${summary || '没有渠道返回结果'}）`)
  } catch (e) {
    message.error(detailText(e?.response?.data?.detail) || e?.message || '发送测试通知失败')
  } finally {
    handoffTesting.value = false
  }
}

async function load() {
  loading.value = true
  try {
    const [cfgResp, tdResp, tdModelsResp, personaResp, handoffResp] = await Promise.all([
      aiChatApi.getConfig(botId),
      aiChatApi.tokendanceStatus().catch(() => null),
      aiChatApi.tokendanceModels().catch(() => null),
      aiChatApi.personas(),
      aiChatApi.getHandoff(botId).catch(() => null),
    ])
    Object.assign(form, cfgResp.data)
    // 产品已用 TokenDance 替代 QBot AI 额度：控制台保存时统一走 TokenDance
    form.ai_source = 'tokendance'
    // 旧后端/旧配置没有该字段时按开启处理，保持原有引用行为
    form.citation_enabled = cfgResp.data?.citation_enabled !== false
    const st = tdResp?.data || {}
    Object.assign(tdStatus, {
      connected: !!st.connected,
      status: st.status || 'disconnected',
      recovery_action: st.recovery_action || null,
      recovery_message: st.recovery_message || '',
      key_hint: st.key_hint || '',
    })
    tdModels.value = tdModelsResp?.data?.items || []
    tdModelsSource.value = tdModelsResp?.data?.source || ''
    tdDefaultModel.value = tdModelsResp?.data?.default_model || 'deepseek-v4.1-flash'
    tdModelsLoading.value = false
    if (!tdModels.value.some((m) => m.id === form.model_code)) {
      form.model_code =
        tdModels.value.find((m) => m.id === tdDefaultModel.value)?.id ||
        tdModels.value[0]?.id ||
        tdDefaultModel.value
    }
    personas.value = personaResp.data || []
    if (handoffResp?.data) applyHandoffStatus(handoffResp.data)
  } finally {
    loading.value = false
  }
  // 知识库单独拉，失败了不该挡住整个页面
  loadKnowledge()
}

async function loadKnowledge() {
  kbLoading.value = true
  try {
    const resp = await aiChatApi.listKnowledge(botId)
    const data = resp?.data && typeof resp.data === 'object' ? resp.data : {}
    const items = Array.isArray(data.items) ? data.items : []
    kbFiles.value = items
      .filter((f) => f && typeof f === 'object')
      .map((f) => ({
        ...f,
        // 旧接口没有 enabled 字段时按启用处理
        enabled: f.enabled !== false,
        chars: num(f.chars),
      }))
    // total_chars 是启用文件总字数（停用文件不计入）
    totalChars.value =
      data.total_chars === undefined || data.total_chars === null
        ? kbFiles.value
            .filter((f) => f.enabled)
            .reduce((sum, f) => sum + num(f.chars), 0)
        : num(data.total_chars)
  } catch (e) {
    kbFiles.value = []
    totalChars.value = 0
  } finally {
    kbLoading.value = false
  }
}

/** 单份资料启停：停用立即不参与检索，向量索引与 FAQ 保留，重新启用无需重建 */
async function toggleKbFile(f, checked) {
  if (!f || f.id === undefined || f.id === null) return
  if (togglingKbIds.value.includes(f.id)) return
  const next = !!checked
  const prev = f.enabled !== false
  if (prev === next) return

  f.enabled = next // 乐观更新，失败回滚
  togglingKbIds.value = [...togglingKbIds.value, f.id]
  try {
    await aiChatApi.updateKnowledge(botId, f.id, { enabled: next })
    message.success(
      next ? `已启用「${f.filename || '这份资料'}」` : `已停用「${f.filename || '这份资料'}」，立即不再参与检索`
    )
    await loadKnowledge()
  } catch (error) {
    f.enabled = prev
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '操作失败，请稍后重试')
  } finally {
    togglingKbIds.value = togglingKbIds.value.filter((id) => id !== f.id)
  }
}

function applyPersona(code) {
  const p = personas.value.find((x) => x.code === code)
  if (!p) return
  form.system_prompt = p.prompt
  message.success(`已填入「${p.name}」模板，可以继续改`)
}

async function uploadFile({ file }) {
  uploading.value = true
  try {
    const resp = await aiChatApi.uploadKnowledge(botId, file)
    const data = resp?.data || {}
    message.success(`已添加「${data.filename || file?.name || '文件'}」（${fmtNum(data.chars)} 字）`)
    await loadKnowledge()
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '上传失败')
  } finally {
    uploading.value = false
  }
}

async function removeKb(f) {
  try {
    await aiChatApi.deleteKnowledge(botId, f.id)
    message.success('已删除')
    await loadKnowledge()
  } catch (e) {
    message.error('删除失败')
  }
}

async function save() {
  saving.value = true
  try {
    const resp = await aiChatApi.saveConfig(botId, {
      enabled: form.enabled,
      ai_source: 'tokendance',
      model_code: form.model_code || null,
      system_prompt: form.system_prompt,
      knowledge: form.knowledge,
      greeting: form.greeting,
      fallback: form.fallback,
      error_text: form.error_text,
      blocked_text: form.blocked_text,
      knowledge_enabled: form.knowledge_enabled,
      citation_enabled: form.citation_enabled !== false,
      scenes: form.scenes || 'group,c2c',
      stream_mode: form.stream_mode || 'auto',
      context_turns: form.context_turns,
      max_tokens: form.max_tokens,
      temperature: form.temperature,
      per_user_daily: form.per_user_daily,
      per_bot_minute: form.per_bot_minute,
      max_input_chars: form.max_input_chars,
    })
    message.success(form.enabled ? '已保存，机器人现在会用 AI 回复了' : '已保存，AI 对话已关闭')
  } finally {
    saving.value = false
  }
}

async function runTest() {
  if (!testInput.value.trim()) {
    message.warning('先输入一句测试内容')
    return
  }
  testing.value = true
  topupRetryMode.value = 'test'
  testResult.value = null
  streamMeta.value = null
  try {
    const resp = await aiChatApi.test(botId, testInput.value.trim())
    testResult.value = resp?.data && typeof resp.data === 'object' ? resp.data : null
  } finally {
    testing.value = false
  }
}

function scrollToTest() {
  nextTick(() => {
    const el = testCard.value?.$el || testCard.value
    el?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

/* ------------------------------ 流式试跑 ------------------------------ */
// 用 fetch + ReadableStream 手解 SSE：POST 用不了 EventSource，
// 而且这里要带 Authorization 头，EventSource 也不支持自定义头。
async function runStreamTest() {
  if (!testInput.value.trim()) {
    message.warning('先输入一句测试内容')
    return
  }
  const auth = useAuthStore()
  streaming.value = true
  topupRetryMode.value = 'stream'
  streamText.value = ''
  testResult.value = null
  streamMeta.value = null
  try {
    const resp = await fetch(`/api/v1/bots/${botId}/ai/test/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${auth.token}`,
      },
      body: JSON.stringify({ text: testInput.value.trim() }),
    })

    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}))
      throw new Error(detailText(err?.detail) || `HTTP ${resp.status}`)
    }

    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      const parts = buffer.split('\n\n')
      buffer = parts.pop() || ''

      for (const part of parts) {
        const line = part.trim()
        if (!line.startsWith('data:')) continue
        let evt
        try {
          evt = JSON.parse(line.slice(5).trim())
        } catch (e) {
          continue
        }
        if (evt.type === 'delta') {
          streamText.value += evt.text
        } else if (evt.type === 'meta') {
          // 来源与检索元数据先于正文到达，先缓存，done 时并入 testResult
          streamMeta.value = {
            citations: Array.isArray(evt.citations) ? evt.citations : [],
            kb_mode: evt.kb_mode || '',
            kb_hit: !!evt.kb_hit,
            kb_chunks: evt.kb_chunks ?? (Array.isArray(evt.citations) ? evt.citations.length : 0),
            rerank_used: !!evt.rerank_used,
            retrieval_ms: evt.retrieval_ms ?? 0,
            provider: evt.provider || 'tokendance',
            handoff_required: !!evt.handoff_required,
            handoff_reason: evt.handoff_reason || '',
            handoff_keyword: evt.handoff_keyword || '',
            handoff_draft: evt.handoff_draft || '',
          }
        } else if (evt.type === 'done') {
          // 结束后交给上面的统计表 + 正文块显示，避免两处重复
          const meta = streamMeta.value || {}
          testResult.value = {
            ok: true,
            answer: evt.text || '',
            error: '',
            model: '',
            model_code: '',
            provider: meta.provider || 'tokendance',
            handoff_required: !!meta.handoff_required,
            handoff_reason: meta.handoff_reason || '',
            handoff_keyword: meta.handoff_keyword || '',
            handoff_draft: meta.handoff_draft || '',
            tokens_in: evt.tokens_in || 0,
            tokens_out: evt.tokens_out || 0,
            cost_tokens:
              (meta.provider || 'tokendance') === 'platform'
                ? (evt.tokens_in || 0) + (evt.tokens_out || 0) * 3
                : 0,
            latency_ms: 0,
            system_prompt: '',
            citations: Array.isArray(meta.citations) ? meta.citations : [],
            kb_mode: meta.kb_mode || '',
            kb_hit: !!meta.kb_hit,
            kb_chunks: meta.kb_chunks ?? (Array.isArray(meta.citations) ? meta.citations.length : 0),
            rerank_used: !!meta.rerank_used,
            retrieval_ms: meta.retrieval_ms ?? 0,
          }
          streamText.value = ''
        } else if (evt.type === 'error') {
          const errText = evt.message || '生成失败'
          if (errText.includes('余额不足')) {
            testResult.value = {
              ok: false,
              error: errText,
              recovery_action: 'top_up_balance',
              provider: 'tokendance',
              tokens_in: 0,
              tokens_out: 0,
              cost_tokens: 0,
              citations: [],
              kb_mode: '',
            }
            topupRetryMode.value = 'stream'
          } else {
            message.error(errText)
          }
        }
      }
    }
  } catch (e) {
    message.error(e.message || '流式试跑失败')
  } finally {
    streaming.value = false
  }
}

const goTokenDance = () => router?.push('/ai')

function openTopupForRetry() {
  topupOpen.value = true
}

function openTopupFromStatus() {
  topupRetryMode.value = ''
  topupOpen.value = true
}

async function onTopupPaid() {
  topupOpen.value = false
  const mode = topupRetryMode.value
  if (!mode) {
    message.success('充值已到账，TokenDance 余额已更新')
    return
  }
  message.success('充值已到账，正在自动重试刚才的试跑…')
  await nextTick()
  if (mode === 'stream') await runStreamTest()
  else await runTest()
}

onMounted(load)
</script>

<style scoped>
.bot-ai {
  max-width: 960px;
}
.credit-alert {
  margin-bottom: 16px;
}
.handoff-preview-alert {
  margin-top: 12px;
}
.section {
  margin-bottom: 16px;
  border-radius: 16px;
}
.balance-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.balance-label {
  font-size: 13px;
  color: var(--brand-text-secondary);
  margin-bottom: 4px;
}
.td-service-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-height: 34px;
}
.td-service-name {
  font-size: 21px;
  font-weight: 800;
  letter-spacing: -0.02em;
}
.td-service-line .hint {
  margin-left: 2px;
}
.option-id {
  color: var(--brand-text-secondary);
  font-size: 12px;
}
.balance-value {
  font-size: 28px;
  font-weight: 800;
  letter-spacing: -0.03em;
  font-variant-numeric: tabular-nums;
}
.balance-value span {
  font-size: 13px;
  font-weight: 500;
  color: var(--brand-text-secondary);
  letter-spacing: 0;
}
.hint {
  margin-left: 8px;
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.answer-box {
  white-space: pre-wrap;
  line-height: 1.7;
  padding: 14px 16px;
  border-radius: 12px;
  background: var(--brand-surface, #f6f8fb);
  border: 1px solid #edf1f7;
}
.cursor {
  display: inline-block;
  margin-left: 2px;
  animation: blink 1s step-end infinite;
}
@keyframes blink {
  50% {
    opacity: 0;
  }
}
.sys-prompt {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  line-height: 1.6;
  color: var(--brand-text-secondary);
}
.persona-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}
.kb-list {
  margin-top: 10px;
  border: 1px solid #edf1f7;
  border-radius: 10px;
  overflow: hidden;
}
.kb-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-bottom: 1px solid #f2f5f9;
  font-size: 13px;
}
.kb-item:last-of-type {
  border-bottom: none;
}
.kb-icon {
  color: var(--brand-text-secondary);
  flex-shrink: 0;
}
.kb-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kb-name-off {
  color: var(--brand-text-secondary);
  text-decoration: line-through;
  text-decoration-color: rgba(91, 100, 114, 0.45);
}
.kb-off-tag {
  flex-shrink: 0;
  font-size: 11px;
  line-height: 1.6;
  padding: 0 6px;
  border-radius: 999px;
  color: var(--brand-text-secondary);
  background: #eef1f5;
}
.kb-meta {
  font-size: 12px;
  color: var(--brand-text-secondary);
  font-variant-numeric: tabular-nums;
}
.kb-del {
  font-size: 12px;
  color: #ef4444;
}
.kb-total {
  padding: 6px 12px;
  font-size: 12px;
  color: var(--brand-text-secondary);
  background: #fafbfd;
}
.kb-empty {
  margin-top: 8px;
  font-size: 12px;
  color: var(--brand-text-secondary);
}
/* ---------------- 试跑参考来源 ---------------- */
.source-block {
  padding: 12px 14px;
  border-radius: 12px;
  background: #fbfcfe;
  border: 1px solid #edf1f7;
}
.source-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.source-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--brand-text);
}
.source-warn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: #b45309;
}
.source-ok {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: #059669;
}
.source-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 10px;
}
.source-card {
  min-width: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: #ffffff;
  border: 1px solid #e8edf5;
}
.source-card.is-uncited {
  border-color: #ffe0b8;
  background: #fffbf5;
}
.source-card-head {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.source-id {
  margin-inline-end: 0;
  flex-shrink: 0;
  font-weight: 700;
}
.source-icon {
  color: var(--brand-text-secondary);
  flex-shrink: 0;
}
.source-file {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--brand-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.source-tags {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  margin: 6px 0;
}
.source-tags :deep(.ant-tag) {
  margin-inline-end: 0;
  font-size: 11.5px;
  line-height: 18px;
}
.source-quote {
  font-size: 12px;
  line-height: 1.65;
  color: var(--brand-text-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
  cursor: help;
}
.source-quote--empty {
  cursor: default;
  color: var(--brand-text-tertiary);
}
.kb-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}
.kb-state {
  font-size: 13px;
  font-weight: 600;
}
.kb-state.on {
  color: #10b981;
}
.kb-state.off {
  color: var(--brand-text-secondary);
}
.kb-mode {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.kb-off-tip {
  margin-bottom: 10px;
  padding: 8px 12px;
  border-radius: 8px;
  background: #fff8e6;
  border: 1px solid #ffe4b3;
  font-size: 12.5px;
  line-height: 1.7;
  color: #8a6d3b;
}
.cite-row {
  margin: 4px 0 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f7faff;
  border: 1px solid #e1ecff;
}
.cite-switch {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.cite-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--brand-text);
}
.cite-label.off {
  color: var(--brand-text-secondary);
}
.cite-state {
  font-size: 12px;
  font-weight: 600;
}
.cite-state.on {
  color: #10b981;
}
.cite-state.off {
  color: var(--brand-text-secondary);
}
.cite-hint {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--brand-text-secondary);
}
.cite-hint code {
  padding: 1px 5px;
  border-radius: 4px;
  background: #eaf2ff;
  color: #146bff;
  font-size: 11.5px;
}
.cite-save-hint {
  margin-left: 4px;
  color: #8a6d3b;
}
.policy-box {
  padding: 12px 14px;
  border-radius: 10px;
  background: #f0f7ff;
  border: 1px solid #d6e6ff;
}
.policy-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: #146bff;
  margin-bottom: 6px;
}
.policy-body {
  font-size: 12.5px;
  line-height: 1.75;
  color: #4a5566;
}
</style>
