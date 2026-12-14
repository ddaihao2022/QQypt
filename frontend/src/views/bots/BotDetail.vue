<template>
  <div class="bot-detail">
    <PageHeader
      :title="bot?.name || '机器人详情'"
      :subtitle="`${bot?.appid || '-'} · 绑定于 ${fmtTime(bot?.created_at)}`"
    >
      <template #extra>
        <a-button type="text" size="small" class="back-btn" @click="goList">← 返回列表</a-button>
        <a-tag v-if="bot?.transport === 'websocket'" color="green">WebSocket</a-tag>
        <a-tag v-else color="blue">Webhook</a-tag>
        <a-tag v-if="bot?.remark" color="default">{{ bot.remark }}</a-tag>
        <a-button type="primary" @click="goAI">AI 对话</a-button>
        <a-button :loading="botLoading" @click="loadBot">刷新</a-button>
      </template>
    </PageHeader>

    <a-card :bordered="false">
      <a-spin :spinning="botLoading && !bot">
        <a-tabs v-model:activeKey="activeTab">
          <!-- ============================ 概览 ============================ -->
          <a-tab-pane key="overview" tab="概览">
            <a-descriptions bordered size="small" :column="{ xs: 1, sm: 1, md: 2 }">
              <a-descriptions-item label="机器人名称">{{ bot?.name || '-' }}</a-descriptions-item>
              <a-descriptions-item label="AppID">
                <span class="mono">{{ bot?.appid || '-' }}</span>
              </a-descriptions-item>
              <a-descriptions-item label="AppSecret">{{ bot?.secret_masked || '—' }}</a-descriptions-item>
              <a-descriptions-item label="状态">
                <a-tag :color="botStatusInfo(bot?.status).color">{{ botStatusInfo(bot?.status).text }}</a-tag>
              </a-descriptions-item>
              <a-descriptions-item label="接入通道">
                <a-tag :color="bot?.transport === 'websocket' ? 'green' : 'blue'">
                  {{ bot?.transport === 'websocket' ? 'WebSocket' : 'Webhook' }}
                </a-tag>
                <span class="hint">{{ bot?.transport === 'websocket' ? wsStateText(bot?.ws_status) : (bot?.callback_verified ? '回调已验证' : '回调待验证') }}</span>
              </a-descriptions-item>
              <a-descriptions-item label="回调地址">
                <span class="mono">{{ bot?.callback_url || '-' }}</span>
              </a-descriptions-item>
              <a-descriptions-item label="最近事件">{{ fmtTime(bot?.last_event_at) }}</a-descriptions-item>
              <a-descriptions-item label="最近错误">
                <span v-if="bot?.last_error" class="error-text">{{ bot.last_error }}</span>
                <span v-else class="hint">无</span>
              </a-descriptions-item>
            </a-descriptions>

            <a-divider orientation="left">备注</a-divider>
            <a-space wrap>
              <a-input
                v-model:value="remarkDraft"
                placeholder="给这个机器人起个好认的名字"
                :maxlength="100"
                style="width: 320px"
                allow-clear
              />
              <a-button type="primary" :loading="savingRemark" :disabled="savingRemark" @click="saveRemark">
                保存备注
              </a-button>
              <span class="hint">备注只影响平台内显示，不会改 QQ 侧的机器人昵称。</span>
            </a-space>

            <a-divider orientation="left">凭据</a-divider>
            <a-space wrap>
              <a-button :loading="verifying" :disabled="verifying" @click="handleVerify">
                重新校验凭据
              </a-button>
              <span class="hint">
                会重新调 /users/@me 校验 AppSecret 并刷新昵称头像；AppSecret 有变就重新校验一次。
              </span>
            </a-space>
            <!-- 待后端提供：单独更换 AppSecret 的表单项（当前只能通过 PATCH /v1/bots/{id} 的 secret 字段，
                 但没有回显校验结果的独立接口，先在详情页用「重新校验凭据」兜底） -->

            <a-divider orientation="left">消息配额</a-divider>
            <a-spin :spinning="quotaLoading">
              <a-progress
                :percent="quotaPercent"
                :status="quotaPercent >= 100 ? 'exception' : 'normal'"
                :stroke-color="quotaPercent >= 90 ? '#ff4d4f' : '#1677ff'"
              />
              <a-row :gutter="16" class="stat-row">
                <a-col :xs="12" :md="6">
                  <div class="stat">
                    <div class="stat-label">总额度</div>
                    <div class="stat-value">{{ num(quota?.quota) }}</div>
                  </div>
                </a-col>
                <a-col :xs="12" :md="6">
                  <div class="stat">
                    <div class="stat-label">已用</div>
                    <div class="stat-value">{{ num(quota?.quota_used) }}</div>
                  </div>
                </a-col>
                <a-col :xs="12" :md="6">
                  <div class="stat">
                    <div class="stat-label">剩余</div>
                    <div class="stat-value">{{ num(quota?.quota_remaining) }}</div>
                  </div>
                </a-col>
                <a-col :xs="12" :md="6">
                  <div class="stat">
                    <div class="stat-label">今日收 / 发</div>
                    <div class="stat-value">
                      {{ num(quota?.today_received) }} / {{ num(quota?.today_sent) }}
                    </div>
                  </div>
                </a-col>
              </a-row>
              <!-- 额度有效期以订阅到期日为基准（续费自动顺延）；后端没给就不占位 -->
              <div v-if="quotaExpiresLine || quotaAccountLine" class="quota-note">
                <span v-if="quotaExpiresLine">专属额度有效期至 {{ quotaExpiresLine }}</span>
                <span v-if="quotaAccountLine">{{ quotaAccountLine }}</span>
              </div>
              <!-- 待后端提供：配额历史趋势（按天）接口，例如 GET /v1/bots/{id}/quota/history，
                   当前只有实时总量与当日收发的口径 -->
            </a-spin>

            <a-divider orientation="left" style="color: #ff4d4f">危险操作</a-divider>
            <a-space wrap>
              <a-popconfirm
                title="删除后密钥、订阅与消息记录都会清除，确认删除？"
                ok-text="删除"
                cancel-text="取消"
                ok-type="danger"
                @confirm="handleRemove"
              >
                <a-button danger :loading="removing">删除机器人</a-button>
              </a-popconfirm>
              <span class="hint">删除后该 AppID 可重新绑定到任意账号。</span>
            </a-space>
          </a-tab-pane>

          <!-- ========================== 接入通道 ========================== -->
          <a-tab-pane key="transport" tab="接入通道">
            <a-spin :spinning="gwLoading && !gw">
              <a-alert
                type="info"
                show-icon
                class="block-alert"
                message="同一个机器人在 QQ 后台只能二选一"
                description="这里选的通道必须和开放平台后台保持一致，否则消息不会到达。切到 WebSocket 请先在后台关掉 Webhook。"
              />

              <div class="transport-grid">
                <!-- Webhook -->
                <div
                  class="transport-card"
                  :class="{ active: draftTransport === 'webhook' }"
                  @click="pickTransport('webhook')"
                >
                  <div class="transport-head">
                    <span class="transport-title">Webhook</span>
                    <a-tag color="blue">QQ 推给我们</a-tag>
                    <a-tag v-if="savedTransport === 'webhook'" color="green">当前通道</a-tag>
                  </div>
                  <ul class="transport-body">
                    <li>需要公网 HTTPS，端口只能是 80 / 443 / 8080 / 8443</li>
                    <li>要在开放平台后台把回调地址填上</li>
                    <li>本地端口必须套反向代理才能被 QQ 回调</li>
                  </ul>
                  <div class="kv">
                    <span class="kv-label">回调地址</span>
                    <div class="kv-main">
                      <span class="mono break">{{ bot?.callback_url || gw?.callback_url || '-' }}</span>
                    </div>
                    <a-button size="small" @click.stop="copyText(bot?.callback_url || gw?.callback_url)">
                      复制
                    </a-button>
                  </div>
                  <div class="kv">
                    <span class="kv-label">校验状态</span>
                    <a-tag :color="bot?.callback_verified ? 'green' : 'orange'">
                      {{ bot?.callback_verified ? '回调已验证' : '待验证' }}
                    </a-tag>
                  </div>
                  <a-alert
                    v-if="gw && gw.callback_port_ok === false"
                    type="error"
                    show-icon
                    class="port-alert"
                    :message="`回调端口不合规：${gw.callback_port_hint || '未知原因'}`"
                    description="端口只能是 80 / 443 / 8080 / 8443，且必须 HTTPS。改好反向代理后回来刷新状态。"
                  />
                </div>

                <!-- WebSocket -->
                <div
                  class="transport-card"
                  :class="{ active: draftTransport === 'websocket' }"
                  @click="pickTransport('websocket')"
                >
                  <div class="transport-head">
                    <span class="transport-title">WebSocket</span>
                    <a-tag color="green">平台主动连网关</a-tag>
                    <a-tag v-if="savedTransport === 'websocket'" color="green">当前通道</a-tag>
                  </div>
                  <ul class="transport-body">
                    <li>不需要公网回调，NAT / 内网也能跑</li>
                    <li>要在开放平台后台把 Webhook 关掉</li>
                    <li>订阅未获批的 intents 会直接被网关断开</li>
                  </ul>
                  <div class="kv">
                    <span class="kv-label">连接状态</span>
                    <span class="state">
                      <span class="dot" :style="{ background: wsStateInfo(gw?.status).color }" />
                      <span :style="{ color: wsStateInfo(gw?.status).color }">{{ wsStateInfo(gw?.status).text }}</span>
                      <a-tag v-if="gw?.running" color="green">进程在跑</a-tag>
                      <a-tag v-else>进程未启动</a-tag>
                    </span>
                  </div>
                  <div class="kv">
                    <span class="kv-label">session / seq</span>
                    <span class="mono">{{ gw?.session_id || '-' }} / {{ gw?.seq ?? '-' }}</span>
                  </div>
                  <div class="kv">
                    <span class="kv-label">生效能力位</span>
                    <div class="kv-main">
                      <a-tag v-for="name in (gw?.intents_detail || [])" :key="name">{{ name }}</a-tag>
                      <span v-if="!(gw?.intents_detail || []).length" class="hint">默认基础位</span>
                    </div>
                  </div>
                  <div v-if="gw?.last_error" class="kv">
                    <span class="kv-label">最近错误</span>
                    <div class="kv-main"><span class="error-text">{{ gw.last_error }}</span></div>
                  </div>
                  <div v-if="!draftIntents.length" class="hint">
                    未勾选任何能力位时会回落到基础位：GUILDS / GUILD_MEMBERS / PUBLIC_GUILD_MESSAGES。
                  </div>
                </div>
              </div>

              <a-divider orientation="left">能力位（intents）</a-divider>
              <a-alert
                type="warning"
                show-icon
                class="block-alert"
                message="订阅未获批的能力会导致网关直接断连"
                description="基础权限只有 频道基础事件 / 频道成员变动 / 公域频道 @ 机器人；标了「需申请」的位请先在开放平台申请通过再勾。"
              />

              <div class="intent-list">
                <div v-for="opt in intentsOptions" :key="opt.name" class="intent-row">
                  <a-checkbox
                    :checked="draftIntents.includes(opt.name)"
                    @change="(e) => toggleIntent(opt.name, e.target.checked)"
                  >
                    <span class="intent-label">{{ opt.label }}</span>
                    <span class="intent-key mono">{{ opt.name }}</span>
                    <a-tag v-if="opt.privileged" color="orange">需申请</a-tag>
                    <a-tag>bit {{ opt.bit }}</a-tag>
                    <span class="hint">{{ (opt.events || []).length }} 个事件</span>
                  </a-checkbox>
                </div>
                <a-empty v-if="!intentsOptions.length" description="能力位列表加载失败，请刷新重试" />
              </div>
              <!-- 待后端提供：每个能力位「是否已在开放平台获批」的查询接口；
                   目前只能靠用户自己在开放平台核对，页面只做风险提示 -->

              <a-space wrap class="apply-row">
                <a-button type="primary" :loading="applying" :disabled="applying" @click="applyTransport">
                  应用通道设置（{{ draftTransport === 'websocket' ? 'WebSocket' : 'Webhook' }}）
                </a-button>
                <a-button :disabled="applying" @click="resetDraft">还原</a-button>
                <span class="hint">应用时会带 auto_start：切到 WebSocket 立即建立连接，切到 Webhook 则停止网关。</span>
              </a-space>

              <a-divider orientation="left">连接控制</a-divider>
              <a-space wrap>
                <a-button
                  :loading="gatewayActionName === 'start'"
                  :disabled="!!gatewayActionName"
                  @click="runGatewayAction('start')"
                >
                  启动
                </a-button>
                <a-button
                  :loading="gatewayActionName === 'stop'"
                  :disabled="!!gatewayActionName"
                  @click="runGatewayAction('stop')"
                >
                  停止
                </a-button>
                <a-button
                  :loading="gatewayActionName === 'restart'"
                  :disabled="!!gatewayActionName"
                  @click="runGatewayAction('restart')"
                >
                  重连
                </a-button>
                <a-button type="text" @click="loadGateway()">刷新状态</a-button>
                <span class="hint">WebSocket 通道下本页每 5 秒自动刷新一次连接状态。</span>
              </a-space>

              <a-descriptions v-if="gw" bordered size="small" :column="{ xs: 1, sm: 1, md: 2 }" class="gw-desc">
                <a-descriptions-item label="当前通道">
                  <a-tag :color="gw.transport === 'websocket' ? 'green' : 'blue'">{{ gw.transport }}</a-tag>
                </a-descriptions-item>
                <a-descriptions-item label="连接状态">{{ wsStateInfo(gw.status).text }}</a-descriptions-item>
                <a-descriptions-item label="回调地址端口">
                  <a-tag :color="gw.callback_port_ok ? 'green' : 'red'">
                    {{ gw.callback_port_ok ? '合规' : '不合规' }}
                  </a-tag>
                  <span class="hint">{{ gw.callback_port_ok ? '' : gw.callback_port_hint }}</span>
                </a-descriptions-item>
                <a-descriptions-item label="session_id">
                  <span class="mono">{{ gw.session_id || '-' }}</span>
                </a-descriptions-item>
                <a-descriptions-item label="最近错误" :span="2">
                  <span v-if="gw.last_error" class="error-text">{{ gw.last_error }}</span>
                  <span v-else class="hint">无</span>
                </a-descriptions-item>
              </a-descriptions>
            </a-spin>
          </a-tab-pane>

          <!-- ========================== 事件订阅 ========================== -->
          <a-tab-pane key="subscriptions" tab="事件订阅">
            <a-spin :spinning="subsLoading && !subs">
              <a-alert type="info" show-icon class="block-alert" message="「空」等于「全部」">
                <template #description>
                  不勾任何事件就保存，表示订阅<strong>全部事件</strong>；只勾一部分，就只把勾选的事件交给下游
                  （快捷回复 / 插件 / 入站转发 / 在线函数）。
                </template>
              </a-alert>

              <div class="subs-toolbar">
                <a-space wrap>
                  <a-button size="small" @click="selectAll">全选（{{ allTypes.length }}）</a-button>
                  <a-button size="small" @click="clearAll">清空</a-button>
                  <a-tag :color="allMode ? 'green' : 'blue'">
                    {{ allMode ? '当前：订阅全部事件' : `当前：仅处理 ${savedCount} 个事件` }}
                  </a-tag>
                  <span class="hint">已选 {{ selectedEvents.length }} / {{ allTypes.length }}</span>
                </a-space>
              </div>

              <div v-for="group in categoryGroups" :key="group.key" class="subs-group">
                <div class="subs-group-head">
                  <a-checkbox
                    :checked="groupState(group).checked"
                    :indeterminate="groupState(group).indeterminate"
                    @change="(e) => toggleGroup(group, e.target.checked)"
                  >
                    <strong>{{ group.label }}</strong>
                    <span class="hint">（{{ groupState(group).sel }}/{{ groupState(group).total }}）</span>
                  </a-checkbox>
                </div>
                <div class="subs-items">
                  <div v-for="item in group.items" :key="item.type" class="subs-item">
                    <a-checkbox
                      :checked="selectedEvents.includes(item.type)"
                      @change="(e) => toggleEvent(item.type, e.target.checked)"
                    >
                      <span class="ev-name">{{ item.name }}</span>
                      <span class="ev-type mono">{{ item.type }}</span>
                      <a-tag :color="sceneInfo(item.scene).color">{{ sceneInfo(item.scene).text }}</a-tag>
                      <a-tag :color="item.replyable ? 'green' : 'default'">
                        {{ item.replyable ? '可回复' : '不可回复' }}
                      </a-tag>
                      <a-tag v-if="item.privileged" color="orange">需申请</a-tag>
                    </a-checkbox>
                    <div v-if="item.desc" class="ev-desc">{{ item.desc }}</div>
                  </div>
                </div>
              </div>
              <a-empty v-if="!categoryGroups.length" description="事件清单加载失败，请刷新重试" />
              <!-- 待后端提供：每个事件的命中统计（收到多少条 / 回复多少条），
                   现有 subscriptions 接口只返回清单与订阅状态 -->

              <a-space wrap class="apply-row">
                <a-button type="primary" :loading="savingSubs" :disabled="savingSubs" @click="saveSubscriptions">
                  保存订阅
                </a-button>
                <a-button :disabled="savingSubs" @click="loadSubscriptions">重新加载</a-button>
                <span class="hint">保存后立刻生效，下一批事件就按新规则筛选。</span>
              </a-space>
            </a-spin>
          </a-tab-pane>

          <!-- ========================== 消息记录 ========================== -->
          <a-tab-pane key="events" tab="消息记录">
            <div class="events-toolbar">
              <a-space wrap>
                <a-switch
                  v-model:checked="onlyMessage"
                  checked-children="只看消息事件"
                  un-checked-children="全部事件"
                  @change="reloadEvents"
                />
                <a-button size="small" :loading="eventsLoading" @click="loadEvents">刷新</a-button>
                <span class="hint">共 {{ eventsTotal }} 条 · 带错误的行可以展开看完整报错</span>
              </a-space>
            </div>

            <a-table
              :columns="eventColumns"
              :data-source="eventsList"
              :loading="eventsLoading"
              row-key="id"
              size="small"
              :pagination="eventsPagination"
              :row-expandable="isExpandable"
              :scroll="{ x: 1430 }"
              @change="onEventsTableChange"
            >
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'created_at'">
                  <span class="mono nowrap">{{ fmtTime(record.created_at) }}</span>
                </template>
                <template v-else-if="column.key === 'event_type'">
                  <a-tag class="ev-type-tag">{{ record.event_type || '-' }}</a-tag>
                </template>
                <template v-else-if="column.key === 'scene'">
                  <a-tag :color="sceneInfo(record.scene).color">{{ sceneInfo(record.scene).text }}</a-tag>
                </template>
                <template v-else-if="column.key === 'content'">
                  <div class="ellipsis" :title="record.content || ''">{{ record.content || '-' }}</div>
                </template>
                <template v-else-if="column.key === 'author_name'">
                  <div class="ellipsis" :title="record.author_name || ''">{{ record.author_name || '-' }}</div>
                </template>
                <template v-else-if="column.key === 'status'">
                  <a-tag :color="statusInfo(record.status).color">{{ statusInfo(record.status).text }}</a-tag>
                </template>
                <template v-else-if="column.key === 'source'">
                  <a-tag v-if="record.source" color="geekblue">{{ sourceInfo(record.source) }}</a-tag>
                  <span v-else class="hint">—</span>
                </template>
                <template v-else-if="column.key === 'reply_summary'">
                  <div class="ellipsis" :title="record.reply_summary || ''">{{ record.reply_summary || '-' }}</div>
                </template>
                <template v-else-if="column.key === 'latency_ms'">
                  <span class="muted nowrap">
                    {{ record.latency_ms === null || record.latency_ms === undefined ? '-' : `${num(record.latency_ms)} ms` }}
                  </span>
                </template>
                <template v-else-if="column.key === 'error'">
                  <a-tooltip v-if="record.error" :title="record.error">
                    <span class="ellipsis reason" :class="reasonTone(record)">
                      {{ record.error }}
                    </span>
                  </a-tooltip>
                  <span v-else class="hint">—</span>
                </template>
              </template>

              <template #expandedRowRender="{ record }">
                <div class="error-block">
                  <div class="error-title">完整错误</div>
                  <pre class="error-pre">{{ record.error || '（无）' }}</pre>
                  <div class="hint">
                    原始报文（raw）与「重新分发 / 重放」能力待后端提供。
                  </div>
                </div>
              </template>

              <template #emptyText>
                <a-empty description="还没有收到事件">
                  <span class="hint">
                    先去「接入通道」确认通道与开放平台一致，再从这里看消息是否进得来。
                  </span>
                </a-empty>
              </template>
            </a-table>
            <!-- 待后端提供：按状态 / 来源 / 时间范围筛选，以及导出 CSV 的查询参数与接口 -->
          </a-tab-pane>

          <!-- ============================ 群管理 ============================ -->
          <a-tab-pane key="group" tab="群管理">
            <a-alert
              type="warning"
              show-icon
              class="block-alert"
              message="群管理要求机器人已进群，并且被群主设为管理员"
            >
              <template #description>
                接口失败时会原样显示 QQ 的错误码：<span class="mono">11282</span> 未授予管理员权限、
                <span class="mono">1100301</span> 不是群成员、<span class="mono">1100104</span> 群已失效。
                按提示去群里给机器人授权即可，本页不缓存任何群数据。
              </template>
            </a-alert>

            <a-space wrap class="group-loader">
              <a-input
                v-model:value="groupOpenid"
                placeholder="group_openid，例如 6C1D4B0E1A2F3C4D"
                style="width: 340px"
                allow-clear
                @press-enter="loadGroup"
              />
              <a-button type="primary" :loading="groupLoading" @click="loadGroup">加载</a-button>
              <span class="hint">group_openid 来自 GROUP_AT_MESSAGE_CREATE 等事件，不是群号。</span>
            </a-space>

            <div v-if="groupLoaded" class="group-head">
              <a-tag color="blue">{{ groupHeadline.name }}</a-tag>
              <span class="mono break">{{ groupOpenid }}</span>
              <span class="hint">成员 {{ groupHeadline.count }} 人</span>
            </div>

            <a-empty
              v-if="!groupLoaded"
              class="group-empty"
              description="填好 group_openid 后点「加载」，四个区块会一起拉取"
            />

            <template v-else>
              <!-- ------------------------ 群成员 ------------------------ -->
              <a-divider orientation="left">
                群成员<template v-if="memberTotal">（{{ memberTotal }}）</template>
              </a-divider>

              <div class="group-toolbar">
                <a-space wrap>
                  <a-input-number
                    v-model:value="muteSeconds"
                    :min="0"
                    :step="60"
                    style="width: 130px"
                  />
                  <span class="hint">秒（0 = 解除禁言）</span>
                  <a-button
                    size="small"
                    :loading="memberMuteBusy === 'selected'"
                    :disabled="!selectedMembers.length || !!memberMuteBusy"
                    @click="muteSelected"
                  >
                    禁言选中（{{ selectedMembers.length }}）
                  </a-button>
                  <a-checkbox v-model:checked="rejectFuture">移除时同时拒绝后续申请</a-checkbox>
                  <a-popconfirm
                    title="确认把选中成员移出群？"
                    ok-text="移出"
                    cancel-text="取消"
                    ok-type="danger"
                    @confirm="removeSelected"
                  >
                    <a-button
                      size="small"
                      danger
                      :loading="memberRemoveBusy"
                      :disabled="!selectedMembers.length"
                    >
                      批量移除
                    </a-button>
                  </a-popconfirm>
                  <a-button size="small" :loading="membersLoading" @click="loadMembers">刷新</a-button>
                </a-space>
              </div>

              <a-table
                :columns="memberColumns"
                :data-source="members"
                :loading="membersLoading"
                row-key="__openid"
                size="small"
                :pagination="memberPagination"
                :row-selection="{ selectedRowKeys: selectedMembers, onChange: onSelectMembers }"
                :scroll="{ x: 900 }"
                @change="onMemberTableChange"
              >
                <template #bodyCell="{ column, record }">
                  <template v-if="column.key === 'member_openid'">
                    <span class="mono break">{{ openidOf(record) || '-' }}</span>
                  </template>
                  <template v-else-if="column.key === 'name'">
                    <span>{{ nameOf(record) }}</span>
                  </template>
                  <template v-else-if="column.key === 'joined_at'">
                    <span class="mono nowrap">{{ joinTimeOf(record) }}</span>
                  </template>
                  <template v-else-if="column.key === 'action'">
                    <a-space size="small">
                      <a-button
                        type="link"
                        size="small"
                        :loading="memberMuteBusy === openidOf(record)"
                        :disabled="!!memberMuteBusy"
                        @click="muteOne(record)"
                      >
                        禁言
                      </a-button>
                      <a-button
                        type="link"
                        size="small"
                        :disabled="!!memberMuteBusy"
                        @click="muteOne(record, 0)"
                      >
                        解禁
                      </a-button>
                      <a-popconfirm
                        title="确认移出该成员？"
                        ok-text="移出"
                        cancel-text="取消"
                        ok-type="danger"
                        @confirm="removeOne(record)"
                      >
                        <a-button type="link" size="small" danger>移出</a-button>
                      </a-popconfirm>
                    </a-space>
                  </template>
                </template>
                <template #emptyText>
                  <a-empty description="没有成员数据（或该群未开放成员列表）" />
                </template>
              </a-table>

              <!-- ------------------------ 黑名单 ------------------------ -->
              <a-divider orientation="left">黑名单（{{ blacklist.length }}）</a-divider>

              <div class="group-toolbar">
                <a-space wrap>
                  <a-input
                    v-model:value="blacklistDraft"
                    placeholder="member_openid，多个用逗号分隔"
                    style="width: 360px"
                    allow-clear
                  />
                  <a-button
                    size="small"
                    type="primary"
                    :loading="blacklistBusy === 'add'"
                    :disabled="!blacklistDraft.trim() || !!blacklistBusy"
                    @click="addBlacklist"
                  >
                    加入黑名单
                  </a-button>
                  <a-button
                    size="small"
                    :loading="blacklistLoading"
                    @click="loadBlacklist"
                  >
                    刷新
                  </a-button>
                </a-space>
              </div>

              <div v-if="blacklist.length" class="blacklist">
                <div v-for="row in blacklist" :key="row.__openid" class="blacklist-row">
                  <span class="mono break">{{ openidOf(row) || '-' }}</span>
                  <span class="hint">{{ nameOf(row) }}</span>
                  <a-button
                    type="link"
                    size="small"
                    danger
                    :loading="blacklistBusy === openidOf(row)"
                    @click="removeBlacklist(row)"
                  >
                    移出
                  </a-button>
                </div>
              </div>
              <a-empty v-else class="group-empty" description="黑名单为空" />

              <!-- ------------------------ 入群申请 ------------------------ -->
              <a-divider orientation="left">入群申请（{{ joinList.length }}）</a-divider>

              <div class="group-toolbar">
                <a-space wrap>
                  <a-button size="small" :loading="joinLoading" @click="loadJoinRequests()">
                    刷新
                  </a-button>
                  <a-button
                    size="small"
                    :disabled="!joinCursor || joinLoading"
                    @click="loadJoinRequests({ append: true })"
                  >
                    下一页
                  </a-button>
                  <span class="hint">
                    通过 / 拒绝后会刷新列表；拒绝理由固定为「拒绝」，需要自定义可走事件里的 join_request_id。
                  </span>
                </a-space>
              </div>

              <div v-if="joinList.length" class="blacklist">
                <div
                  v-for="row in joinList"
                  :key="row.__key"
                  class="blacklist-row join-row"
                >
                  <span class="mono break">{{ requestIdOf(row) || '-' }}</span>
                  <span class="hint">{{ openidOf(row) || '—' }}</span>
                  <span class="hint nowrap">{{ fmtTime(row.join_time || row.created_at) }}</span>
                  <a-space size="small">
                    <a-button
                      type="link"
                      size="small"
                      :loading="joinBusy === `a-${requestIdOf(row)}`"
                      :disabled="!!joinBusy"
                      @click="approveJoin(row, true)"
                    >
                      通过
                    </a-button>
                    <a-button
                      type="link"
                      size="small"
                      danger
                      :loading="joinBusy === `r-${requestIdOf(row)}`"
                      :disabled="!!joinBusy"
                      @click="approveJoin(row, false)"
                    >
                      拒绝
                    </a-button>
                  </a-space>
                </div>
              </div>
              <a-empty v-else class="group-empty" description="没有待处理的入群申请" />

              <!-- ------------------------ 群信息 ------------------------ -->
              <a-divider orientation="left">群信息</a-divider>

              <a-space wrap class="group-toolbar">
                <a-button size="small" :loading="groupInfoLoading" @click="loadGroupInfo">
                  刷新群信息
                </a-button>
                <span class="hint">官方返回的原始结构，字段随版本变化，这里不做裁剪。</span>
              </a-space>

              <pre class="json-pre">{{ groupInfoText }}</pre>
            </template>
          </a-tab-pane>
        </a-tabs>
      </a-spin>
    </a-card>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Modal, message } from 'ant-design-vue'
import dayjs from 'dayjs'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { eventsApi } from '@/api/events'

const props = defineProps({
  id: { type: [String, Number], default: '' },
})

const router = useRouter()

const botId = computed(() => {
  const parsed = Number(props.id)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
})

// AI 对话是独立页面（配置项多，塞进 Tab 会把详情页撑爆）
const goAI = () => {
  if (botId.value) router.push(`/bots/${botId.value}/ai`)
}

const activeTab = ref('overview')

/* ------------------------------- 通用工具 ------------------------------- */

// 任何数值字段都可能是 null / 字符串，统一兜底成数字
const num = (value) => {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

// 后端时间是不带时区的 datetime.utcnow，补 Z 后转本地时区展示
const fmtTime = (value) => {
  if (!value) return '-'
  const raw = String(value)
  const iso = /[zZ]|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw.replace(' ', 'T')}Z`
  const parsed = dayjs(iso)
  return parsed.isValid() ? parsed.format('YYYY-MM-DD HH:mm:ss') : raw
}

// 只到日期：额度有效期这类「到哪天」的展示不需要秒
const fmtDate = (value) => {
  if (!value) return ''
  const raw = String(value)
  const iso = /[zZ]|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw.replace(' ', 'T')}Z`
  const parsed = dayjs(iso)
  return parsed.isValid() ? parsed.format('YYYY-MM-DD') : ''
}

const copyText = async (text) => {
  if (!text) {
    message.warning('没有可复制的内容')
    return
  }
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
    } else {
      const el = document.createElement('textarea')
      el.value = text
      el.style.position = 'fixed'
      el.style.opacity = '0'
      document.body.appendChild(el)
      el.select()
      document.execCommand('copy')
      document.body.removeChild(el)
    }
    message.success('已复制')
  } catch (error) {
    message.error('复制失败，请手动选中复制')
  }
}

const BOT_STATUS = {
  active: { color: 'green', text: '正常' },
  inactive: { color: 'default', text: '停用' },
  trial: { color: 'blue', text: '试用' },
  expired: { color: 'red', text: '已过期' },
}
const botStatusInfo = (status) => BOT_STATUS[status] || { color: 'default', text: status || '未知' }

const WS_STATE = {
  online: { color: '#52c41a', text: '在线' },
  connecting: { color: '#faad14', text: '连接中' },
  reconnecting: { color: '#faad14', text: '重连中' },
  error: { color: '#ff4d4f', text: '连接异常' },
  offline: { color: '#bfbfbf', text: '未连接' },
}
const wsStateInfo = (status) => WS_STATE[status] || { color: '#bfbfbf', text: status || '未连接' }
const wsStateText = (status) => wsStateInfo(status).text

const SCENE = {
  group: { color: 'blue', text: '群聊' },
  c2c: { color: 'purple', text: '单聊' },
  channel: { color: 'cyan', text: '频道' },
  system: { color: 'default', text: '系统' },
}
const sceneInfo = (scene) => SCENE[scene] || { color: 'default', text: scene || '未知' }

const STATUS = {
  received: { color: 'blue', text: '已接收' },
  processed: { color: 'green', text: '已处理' },
  skipped: { color: 'default', text: '未命中' },
  blocked: { color: 'orange', text: '已拦截' },
  failed: { color: 'red', text: '失败' },
}
const statusInfo = (status) => STATUS[status] || { color: 'default', text: status || '未知' }

const SOURCE = {
  quick_reply: '快捷回复',
  plugin: '插件',
  inbound_api: '入站转发',
  online_function: '在线函数',
  none: '无命中',
}
const sourceInfo = (source) => SOURCE[source] || source

/**
 * 「原因」这一列的颜色：
 * - failed：真出问题了（红）
 * - blocked：敏感词拦截（橙）
 * - skipped：正常跳过，只是说明为什么没回（灰）
 */
const reasonTone = (record) => {
  if (record.status === 'failed') return 'reason-failed'
  if (record.status === 'blocked') return 'reason-blocked'
  return 'reason-skipped'
}

/* ------------------------------- 概览数据 ------------------------------- */

const bot = ref(null)
const botLoading = ref(false)
const remarkDraft = ref('')
const savingRemark = ref(false)
const verifying = ref(false)
const removing = ref(false)

const quota = ref(null)
const quotaLoading = ref(false)

const quotaPercent = computed(() => {
  const total = num(quota.value?.quota)
  const used = num(quota.value?.quota_used)
  if (total <= 0) return 0
  return Math.min(100, Math.round((used / total) * 100))
})

// 「专属额度有效期至 X」：后端给 quota_expires_at 才显示（续费自动顺延）
const quotaExpiresLine = computed(() => fmtDate(quota.value?.quota_expires_at))

// 「共享额度 剩余 N 条（有效期至 X）」：老接口没这两个字段时整行不渲染
const quotaAccountLine = computed(() => {
  const left = quota.value?.account_quota_remaining
  if (left === undefined || left === null) return ''
  const raw = quota.value?.account_quota_expires_at
  const day = raw ? fmtDate(raw) : ''
  return `共享额度 剩余 ${num(left).toLocaleString()} 条${day ? `（有效期至 ${day}）` : ''}`
})

const loadBot = async ({ silent = false } = {}) => {
  if (!botId.value) return
  if (!silent) botLoading.value = true
  try {
    const res = await botsApi.get(botId.value)
    bot.value = res.data || null
    if (bot.value) remarkDraft.value = bot.value.remark || ''
  } catch (error) {
    if (!silent && !error?.response) message.error('机器人信息加载失败，请检查网络')
  } finally {
    if (!silent) botLoading.value = false
  }
}

const loadQuota = async () => {
  if (!botId.value) return
  quotaLoading.value = true
  try {
    const res = await botsApi.quota(botId.value)
    quota.value = res.data || null
  } catch (error) {
    if (!error?.response) message.error('配额加载失败，请检查网络')
  } finally {
    quotaLoading.value = false
  }
}

const saveRemark = async () => {
  if (!botId.value) return
  savingRemark.value = true
  try {
    const res = await botsApi.update(botId.value, { remark: remarkDraft.value.trim() || null })
    bot.value = res.data || bot.value
    remarkDraft.value = bot.value?.remark || ''
    message.success('备注已保存')
  } catch (error) {
    if (!error?.response) message.error('保存失败，请检查网络')
  } finally {
    savingRemark.value = false
  }
}

const handleVerify = async () => {
  if (!botId.value) return
  verifying.value = true
  try {
    const res = await botsApi.verify(botId.value)
    const data = res.data || {}
    if (data.bot) bot.value = data.bot
    // 后端会区分「凭据有效但回调未校验」和「回调已验证」，照原话展示
    message.success(data.message || '凭据校验通过')
  } catch (error) {
    const detail = error?.response?.data?.detail
    if (detail) message.error(typeof detail === 'string' ? detail : '凭据校验失败')
    else if (!error?.response) message.error('校验失败，请检查网络')
  } finally {
    verifying.value = false
  }
}

const handleRemove = async () => {
  if (!botId.value) return
  removing.value = true
  try {
    await botsApi.remove(botId.value)
    message.success('机器人已删除')
    router.push('/bots')
  } catch (error) {
    if (!error?.response) message.error('删除失败，请检查网络')
  } finally {
    removing.value = false
  }
}

/* ------------------------------- 接入通道 ------------------------------- */

const gw = ref(null)
const gwLoading = ref(false)
const intentsOptions = ref([])
const draftTransport = ref('webhook')
const draftIntents = ref([])
const applying = ref(false)
const gatewayActionName = ref('')

const savedTransport = computed(() => gw.value?.transport || bot.value?.transport || 'webhook')

const loadGateway = async ({ silent = false } = {}) => {
  if (!botId.value) return
  if (!silent) gwLoading.value = true
  try {
    const res = await botsApi.gateway(botId.value)
    gw.value = res.data || null
    // 轮询刷新（silent）不能覆盖用户正在编辑的草稿
    if (!silent && gw.value) {
      draftTransport.value = gw.value.transport || 'webhook'
      draftIntents.value = [...(gw.value.intents_detail || [])]
    }
  } catch (error) {
    if (!silent && !error?.response) message.error('网关状态加载失败，请检查网络')
  } finally {
    if (!silent) gwLoading.value = false
  }
}

const loadIntents = async () => {
  try {
    const res = await eventsApi.intents()
    const data = res.data || {}
    intentsOptions.value = Array.isArray(data.options) ? data.options : []
  } catch (error) {
    if (!error?.response) message.error('能力位列表加载失败，请检查网络')
  }
}

const pickTransport = (value) => {
  draftTransport.value = value
}

const toggleIntent = (name, checked) => {
  if (checked) {
    if (!draftIntents.value.includes(name)) draftIntents.value = [...draftIntents.value, name]
  } else {
    draftIntents.value = draftIntents.value.filter((item) => item !== name)
  }
}

const resetDraft = () => {
  draftTransport.value = savedTransport.value
  draftIntents.value = [...(gw.value?.intents_detail || [])]
}

const applyTransport = async () => {
  if (!botId.value) return
  applying.value = true
  try {
    const res = await botsApi.setTransport(botId.value, {
      transport: draftTransport.value,
      intents: draftIntents.value,
      auto_start: true,
    })
    gw.value = res.data || gw.value
    message.success(
      draftTransport.value === 'websocket'
        ? '已切到 WebSocket，正在建立连接'
        : '已切到 Webhook，请确认开放平台后台填的是这个回调地址',
    )
    await Promise.all([loadBot({ silent: true }), loadGateway({ silent: true })])
  } catch (error) {
    // 后端的 detail 会说明是「网关启动失败」还是「intents 未获批」之类
    if (!error?.response) message.error('切换失败，请检查网络')
    await loadGateway({ silent: true })
  } finally {
    applying.value = false
  }
}

const runGatewayAction = async (action) => {
  if (!botId.value) return
  gatewayActionName.value = action
  try {
    const res = await botsApi.gatewayAction(botId.value, action)
    const data = res.data || {}
    const labels = { start: '已启动网关', stop: '已停止网关', restart: '已重连网关' }
    if (data.ok === false) message.warning(data.message || '操作未完成')
    else message.success(data.message || labels[action] || '操作完成')
    await Promise.all([loadGateway({ silent: true }), loadBot({ silent: true })])
  } catch (error) {
    if (!error?.response) message.error('操作失败，请检查网络')
  } finally {
    gatewayActionName.value = ''
  }
}

// WebSocket 状态需要轮询：只在「接入通道」页可见且当前是 WS 通道时跑
let pollTimer = null
const startPolling = () => {
  stopPolling()
  pollTimer = window.setInterval(() => {
    if (activeTab.value !== 'transport') return
    if (savedTransport.value !== 'websocket') return
    loadGateway({ silent: true })
  }, 5000)
}
const stopPolling = () => {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

/* ------------------------------- 事件订阅 ------------------------------- */

const subs = ref(null)
const subsLoading = ref(false)
const savingSubs = ref(false)
const selectedEvents = ref([])
const allMode = ref(true)

const CATEGORY_LABELS = {
  system: '系统事件',
  guild: '频道',
  channel: '子频道',
  member: '频道成员',
  message: '消息',
  reaction: '表情表态',
  group_life: '群生命周期',
  group_member: '群成员',
  friend: '好友与单聊授权',
  interaction: '互动',
  audit: '审核',
  forum: '论坛',
  audio: '语音',
  other: '其他',
}

const allTypes = computed(() => (subs.value?.available || []).map((item) => item.type))
const savedCount = computed(() => (subs.value?.subscribed || []).length)

const categoryGroups = computed(() => {
  const groups = new Map()
  for (const item of subs.value?.available || []) {
    const key = item.category || 'other'
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(item)
  }
  return [...groups.entries()].map(([key, items]) => ({
    key,
    label: CATEGORY_LABELS[key] || key,
    items,
  }))
})

const groupState = (group) => {
  const total = group.items.length
  const sel = group.items.filter((item) => selectedEvents.value.includes(item.type)).length
  return { sel, total, checked: total > 0 && sel === total, indeterminate: sel > 0 && sel < total }
}

const loadSubscriptions = async () => {
  if (!botId.value) return
  subsLoading.value = true
  try {
    const res = await botsApi.subscriptions(botId.value)
    const data = res.data || {}
    subs.value = data
    const subscribed = Array.isArray(data.subscribed) ? data.subscribed : []
    selectedEvents.value = [...subscribed]
    // all_events 为真（或订阅列表为空）表示「订阅全部」
    allMode.value = data.all_events === undefined ? subscribed.length === 0 : !!data.all_events
  } catch (error) {
    if (!error?.response) message.error('订阅信息加载失败，请检查网络')
  } finally {
    subsLoading.value = false
  }
}

const toggleEvent = (type, checked) => {
  if (checked) {
    if (!selectedEvents.value.includes(type)) selectedEvents.value = [...selectedEvents.value, type]
  } else {
    selectedEvents.value = selectedEvents.value.filter((item) => item !== type)
  }
}

const toggleGroup = (group, checked) => {
  const types = group.items.map((item) => item.type)
  if (checked) {
    selectedEvents.value = [...new Set([...selectedEvents.value, ...types])]
  } else {
    selectedEvents.value = selectedEvents.value.filter((item) => !types.includes(item))
  }
}

const selectAll = () => {
  selectedEvents.value = [...allTypes.value]
}

const clearAll = () => {
  selectedEvents.value = []
}

const doSaveSubscriptions = async (events) => {
  savingSubs.value = true
  try {
    const res = await botsApi.setSubscriptions(botId.value, events)
    const data = res.data || {}
    allMode.value = data.all_events === undefined ? events.length === 0 : !!data.all_events
    message.success(
      allMode.value ? '已保存：订阅全部事件' : `已保存：仅处理 ${events.length} 个事件`,
    )
    await loadSubscriptions()
  } catch (error) {
    if (!error?.response) message.error('保存失败，请检查网络')
  } finally {
    savingSubs.value = false
  }
}

const saveSubscriptions = () => {
  if (!botId.value) return
  const events = [...selectedEvents.value]
  if (events.length === 0) {
    // 空数组在平台语义里是「全部」，必须让用户明确确认一次
    Modal.confirm({
      title: '确认订阅全部事件？',
      content: '没有勾选任何事件时，平台语义是「订阅全部事件」。保存后所有事件都会进入处理流程。',
      okText: '订阅全部',
      cancelText: '返回勾选',
      onOk: () => doSaveSubscriptions([]),
    })
    return
  }
  doSaveSubscriptions(events)
}

/* ------------------------------- 消息记录 ------------------------------- */

const eventsList = ref([])
const eventsTotal = ref(0)
const eventsLoading = ref(false)
const onlyMessage = ref(true)
const pageState = ref({ skip: 0, limit: 20 })

const eventColumns = [
  { title: '时间', key: 'created_at', width: 170 },
  { title: '事件类型', key: 'event_type', width: 220, ellipsis: true },
  { title: '场景', key: 'scene', width: 90 },
  { title: '内容', key: 'content', width: 240 },
  { title: '作者', key: 'author_name', width: 120 },
  { title: '状态', key: 'status', width: 100 },
  { title: '命中来源', key: 'source', width: 110 },
  { title: '回复摘要', key: 'reply_summary', width: 200 },
  { title: '耗时', key: 'latency_ms', width: 90 },
  { title: '错误', key: 'error', width: 90 },
]

const eventsPagination = computed(() => ({
  current: Math.floor(pageState.value.skip / pageState.value.limit) + 1,
  pageSize: pageState.value.limit,
  total: eventsTotal.value,
  showSizeChanger: true,
  pageSizeOptions: ['20', '50', '100'],
  showTotal: (total) => `共 ${total} 条`,
  size: 'small',
}))

const isExpandable = (record) => !!record?.error

const loadEvents = async () => {
  if (!botId.value) return
  eventsLoading.value = true
  try {
    const res = await botsApi.events(botId.value, {
      skip: pageState.value.skip,
      limit: pageState.value.limit,
      only_message: onlyMessage.value,
    })
    const data = res.data || {}
    eventsList.value = Array.isArray(data.events) ? data.events : []
    eventsTotal.value = num(data.total)
  } catch (error) {
    if (!error?.response) message.error('消息记录加载失败，请检查网络')
  } finally {
    eventsLoading.value = false
  }
}

const onEventsTableChange = (pagination) => {
  const pageSize = pagination?.pageSize || pageState.value.limit
  const current = pagination?.current || 1
  pageState.value.limit = pageSize
  pageState.value.skip = (current - 1) * pageSize
  loadEvents()
}

const reloadEvents = () => {
  pageState.value.skip = 0
  loadEvents()
}

/* ------------------------------- 群管理 ------------------------------- */
// 群管理接口全部转发到 QQ 官方，失败时后端 detail 里带 [错误码] 原因，
// 这里不做任何本地缓存，每次操作后都重新拉一遍对应区块。

const groupOpenid = ref('')
const groupLoaded = ref(false)
const groupLoading = ref(false)
const groupInfo = ref(null)
const groupInfoLoading = ref(false)

const members = ref([])
const memberTotal = ref(0)
const membersLoading = ref(false)
const memberPage = ref({ limit: 20, offset: 0 })
const selectedMembers = ref([])
const muteSeconds = ref(600)
const rejectFuture = ref(false)
const memberMuteBusy = ref('')
const memberRemoveBusy = ref(false)

const blacklist = ref([])
const blacklistLoading = ref(false)
const blacklistDraft = ref('')
const blacklistBusy = ref('')

const joinList = ref([])
const joinCursor = ref('')
const joinLoading = ref(false)
const joinBusy = ref('')

const groupId = () => String(groupOpenid.value || '').trim()

// 官方返回的数组字段名在不同版本里不一样，按可能性依次取
const pickList = (data, keys) => {
  for (const key of keys) {
    const value = data?.[key]
    if (Array.isArray(value)) return value
  }
  return []
}

const openidOf = (row) => row?.member_openid || row?.openid || row?.user_openid || row?.union_openid || ''
const nameOf = (row) => row?.username || row?.nickname || row?.card || row?.remark || '-'
const joinTimeOf = (row) => fmtTime(row?.joined_at || row?.join_time || row?.created_at)
const requestIdOf = (row) => row?.join_request_id || row?.request_id || row?.id || ''

const memberColumns = [
  { title: 'member_openid', key: 'member_openid', width: 300 },
  { title: '昵称', key: 'name', width: 160 },
  { title: '加入时间', key: 'joined_at', width: 170 },
  { title: '操作', key: 'action', width: 200, fixed: 'right' },
]

const memberPagination = computed(() => ({
  current: Math.floor(memberPage.value.offset / memberPage.value.limit) + 1,
  pageSize: memberPage.value.limit,
  total: memberTotal.value,
  showSizeChanger: true,
  pageSizeOptions: ['20', '50', '100'],
  showTotal: (total) => `共 ${total} 人`,
  size: 'small',
}))

const groupInfoText = computed(() => {
  if (!groupInfo.value) return '（尚未加载）'
  try {
    return JSON.stringify(groupInfo.value, null, 2)
  } catch (error) {
    return String(groupInfo.value)
  }
})

// 顶部那一行摘要：官方字段名随版本变，这里多兜几种
const groupHeadline = computed(() => {
  const info = groupInfo.value || {}
  return {
    name: info.group_name || info.name || info.group_nick || '（未命名群）',
    count: num(info.member_count ?? info.member_num ?? memberTotal.value),
  }
})

const loadMembers = async () => {
  if (!botId.value || !groupId()) return
  membersLoading.value = true
  try {
    const res = await botsApi.groupMembers(botId.value, groupId(), {
      limit: memberPage.value.limit,
      offset: memberPage.value.offset,
    })
    const data = res.data || {}
    members.value = pickList(data, ['members', 'items', 'list']).map((row, index) => ({
      ...row,
      // 官方偶尔不给 openid，兜个 key 免得表格行重复告警
      __openid: openidOf(row) || `m-${memberPage.value.offset + index}`,
    }))
    memberTotal.value = num(data.total ?? members.value.length)
    selectedMembers.value = []
  } catch (error) {
    if (!error?.response) message.error('群成员加载失败，请检查网络')
  } finally {
    membersLoading.value = false
  }
}

const loadGroupInfo = async ({ silent = false } = {}) => {
  if (!botId.value || !groupId()) return
  groupInfoLoading.value = true
  try {
    const res = await botsApi.groupInfo(botId.value, groupId())
    groupInfo.value = res.data || null
    if (!silent) message.success('群信息已刷新')
  } catch (error) {
    if (!error?.response) message.error('群信息加载失败，请检查网络')
  } finally {
    groupInfoLoading.value = false
  }
}

const loadBlacklist = async () => {
  if (!botId.value || !groupId()) return
  blacklistLoading.value = true
  try {
    const res = await botsApi.groupBlacklist(botId.value, groupId(), { limit: 100 })
    const data = res.data || {}
    blacklist.value = pickList(data, ['blacklist', 'members', 'items', 'list']).map(
      (row, index) => ({
        ...row,
        __openid: openidOf(row) || `b-${index}`,
      }),
    )
  } catch (error) {
    if (!error?.response) message.error('黑名单加载失败，请检查网络')
  } finally {
    blacklistLoading.value = false
  }
}

const loadJoinRequests = async ({ append = false } = {}) => {
  if (!botId.value || !groupId()) return
  joinLoading.value = true
  try {
    const params = { limit: 20 }
    if (append && joinCursor.value) params.cursor = joinCursor.value
    const res = await botsApi.joinRequests(botId.value, groupId(), params)
    const data = res.data || {}
    const list = pickList(data, ['requests', 'join_requests', 'items', 'list']).map(
      (row, index) => ({ ...row, __key: requestIdOf(row) || `j-${index}` }),
    )
    joinList.value = append ? [...joinList.value, ...list] : list
    joinCursor.value = data.cursor || data.next_cursor || ''
  } catch (error) {
    if (!error?.response) message.error('入群申请加载失败，请检查网络')
  } finally {
    joinLoading.value = false
  }
}

// 点「加载」：先取群信息（不通说明没进群/没授权），通了再并发拉三个区块
const loadGroup = async () => {
  if (!botId.value) return
  if (!groupId()) {
    message.warning('先填 group_openid')
    return
  }
  groupLoading.value = true
  try {
    const res = await botsApi.groupInfo(botId.value, groupId())
    groupInfo.value = res.data || null
    groupLoaded.value = true
    memberPage.value = { limit: memberPage.value.limit, offset: 0 }
    selectedMembers.value = []
    await Promise.all([loadMembers(), loadBlacklist(), loadJoinRequests()])
    message.success('群数据已加载')
  } catch (error) {
    groupLoaded.value = false
    groupInfo.value = null
    if (!error?.response) message.error('群信息加载失败，请检查网络')
  } finally {
    groupLoading.value = false
  }
}

const onSelectMembers = (keys) => {
  selectedMembers.value = Array.isArray(keys) ? keys : []
}

const onMemberTableChange = (pagination) => {
  const pageSize = pagination?.pageSize || memberPage.value.limit
  const current = pagination?.current || 1
  memberPage.value.limit = pageSize
  memberPage.value.offset = (current - 1) * pageSize
  loadMembers()
}

const muteOne = async (record, seconds = null) => {
  const openid = openidOf(record)
  if (!openid) {
    message.warning('这条记录没有 member_openid')
    return
  }
  const target = seconds === null ? num(muteSeconds.value) : num(seconds)
  memberMuteBusy.value = openid
  try {
    await botsApi.muteGroupMember(botId.value, groupId(), {
      member_openid: openid,
      mute_seconds: Math.max(0, target),
    })
    message.success(target > 0 ? `已禁言 ${target} 秒` : '已解除禁言')
    await loadMembers()
  } catch (error) {
    if (!error?.response) message.error('禁言失败，请检查网络')
  } finally {
    memberMuteBusy.value = ''
  }
}

const muteSelected = async () => {
  const ids = [...selectedMembers.value]
  if (!ids.length) {
    message.warning('先勾选成员')
    return
  }
  const target = Math.max(0, num(muteSeconds.value))
  memberMuteBusy.value = 'selected'
  let okCount = 0
  const errors = []
  for (const openid of ids) {
    try {
      await botsApi.muteGroupMember(botId.value, groupId(), {
        member_openid: openid,
        mute_seconds: target,
      })
      okCount += 1
    } catch (error) {
      errors.push(openid)
    }
  }
  memberMuteBusy.value = ''
  if (okCount) message.success(`已对 ${okCount} 名成员设置${target > 0 ? `禁言 ${target} 秒` : '解禁'}`)
  if (errors.length) message.warning(`${errors.length} 名成员处理失败，稍后重试`)
  await loadMembers()
}

const removeMembersByIds = async (ids) => {
  memberRemoveBusy.value = true
  try {
    await botsApi.removeGroupMembers(botId.value, groupId(), {
      member_openids: ids,
      reject_future: rejectFuture.value,
    })
    message.success(`已移出 ${ids.length} 名成员`)
    await Promise.all([loadMembers(), loadBlacklist()])
  } catch (error) {
    if (!error?.response) message.error('移除失败，请检查网络')
  } finally {
    memberRemoveBusy.value = false
  }
}

const removeSelected = () => {
  const ids = [...selectedMembers.value]
  if (!ids.length) {
    message.warning('先勾选成员')
    return
  }
  removeMembersByIds(ids)
}

const removeOne = (record) => {
  const openid = openidOf(record)
  if (!openid) {
    message.warning('这条记录没有 member_openid')
    return
  }
  removeMembersByIds([openid])
}

const addBlacklist = async () => {
  const ids = String(blacklistDraft.value || '')
    .split(/[,;\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
  if (!ids.length) {
    message.warning('先填 member_openid')
    return
  }
  blacklistBusy.value = 'add'
  try {
    await botsApi.addGroupBlacklist(botId.value, groupId(), ids)
    message.success(`已加入黑名单：${ids.length} 个`)
    blacklistDraft.value = ''
    await loadBlacklist()
  } catch (error) {
    if (!error?.response) message.error('加入黑名单失败，请检查网络')
  } finally {
    blacklistBusy.value = ''
  }
}

const removeBlacklist = async (record) => {
  const openid = openidOf(record)
  if (!openid) {
    message.warning('这条记录没有 member_openid')
    return
  }
  blacklistBusy.value = openid
  try {
    await botsApi.removeGroupBlacklist(botId.value, groupId(), [openid])
    message.success('已移出黑名单')
    await loadBlacklist()
  } catch (error) {
    if (!error?.response) message.error('移出黑名单失败，请检查网络')
  } finally {
    blacklistBusy.value = ''
  }
}

const approveJoin = async (record, approve) => {
  const requestId = requestIdOf(record)
  if (!requestId) {
    message.warning('这条申请没有 request_id')
    return
  }
  joinBusy.value = `${approve ? 'a' : 'r'}-${requestId}`
  try {
    await botsApi.approveJoinRequest(botId.value, groupId(), requestId, {
      approve,
      reason: approve ? '' : '拒绝',
    })
    message.success(approve ? '已通过申请' : '已拒绝申请')
    await loadJoinRequests()
  } catch (error) {
    if (!error?.response) message.error('审批失败，请检查网络')
  } finally {
    joinBusy.value = ''
  }
}

/* ------------------------------- 生命周期 ------------------------------- */
// 进哪个页签就拉哪份数据，保证状态是最新的
const loadTab = (key) => {
  if (key === 'overview') loadQuota()
  else if (key === 'transport') Promise.all([loadGateway(), loadIntents()])
  else if (key === 'subscriptions') loadSubscriptions()
  else if (key === 'events') loadEvents()
  else if (key === 'group' && groupLoaded.value) {
    Promise.all([loadMembers(), loadBlacklist(), loadJoinRequests()])
  }
}

watch(activeTab, (key) => loadTab(key))

watch(
  () => props.id,
  async () => {
    if (!botId.value) return
    bot.value = null
    quota.value = null
    gw.value = null
    subs.value = null
    eventsList.value = []
    eventsTotal.value = 0
    pageState.value = { skip: 0, limit: 20 }
    // 换机器人后群数据必须清干净，避免把上一个机器人的群信息留在页面上
    groupOpenid.value = ''
    groupLoaded.value = false
    groupInfo.value = null
    members.value = []
    memberTotal.value = 0
    selectedMembers.value = []
    memberPage.value = { limit: 20, offset: 0 }
    blacklist.value = []
    blacklistDraft.value = ''
    joinList.value = []
    joinCursor.value = ''
    await Promise.all([loadBot(), loadQuota()])
    if (activeTab.value !== 'overview') loadTab(activeTab.value)
  },
)

onMounted(async () => {
  if (!botId.value) {
    message.error('机器人 ID 无效')
    router.replace('/bots')
    return
  }
  await Promise.all([loadBot(), loadQuota()])
  startPolling()
})

onUnmounted(() => {
  // 组件卸载必须清掉 5 秒轮询，否则会一直打接口
  stopPolling()
})

const goList = () => router.push('/bots')
</script>

<style scoped>
.back-btn {
  padding-left: 0;
  color: var(--apple-text-tertiary);
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.break {
  word-break: break-all;
}

.nowrap {
  white-space: nowrap;
}

.hint {
  color: var(--apple-text-tertiary);
  font-size: 12px;
  line-height: 1.6;
}

.muted {
  color: var(--apple-text-secondary);
}

.error-text {
  color: #cf1322;
  font-size: 13px;
  white-space: pre-wrap;
  word-break: break-word;
}

/* 事件表「原因」列：一眼分清「出错了」和「正常跳过」 */
.reason {
  display: inline-block;
  max-width: 320px;
  font-size: 12.5px;
  line-height: 1.5;
  cursor: help;
}
.reason-failed {
  color: #cf1322;
}
.reason-blocked {
  color: #d46b08;
}
.reason-skipped {
  color: var(--brand-text-tertiary);
}

.block-alert {
  margin-bottom: 16px;
}

/* 概览 */
.stat-row {
  margin-top: 16px;
}

.stat {
  padding: 12px 14px;
  background: var(--apple-bg);
  border-radius: 8px;
  height: 100%;
}

.stat-label {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}

.stat-value {
  font-size: 20px;
  font-weight: 600;
  margin-top: 4px;
}

/* 额度有效期：跟随订阅到期日，一小行说明，不动上面的统计块布局 */
.quota-note {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  margin-top: 8px;
  font-size: 12px;
  color: var(--brand-text-tertiary);
}

/* 通道 */
.transport-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 16px;
}

.transport-card {
  border: 1px solid var(--apple-border);
  border-radius: 10px;
  padding: 16px;
  cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.2s;
  background: #fff;
}

.transport-card:hover {
  border-color: var(--apple-blue);
}

.transport-card.active {
  border-color: var(--apple-blue);
  box-shadow: 0 0 0 2px rgba(22, 119, 255, 0.12);
}

.transport-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.transport-title {
  font-size: 16px;
  font-weight: 600;
}

.transport-body {
  margin: 0 0 12px;
  padding-left: 18px;
  color: var(--apple-text-secondary);
  font-size: 13px;
  line-height: 1.8;
}

.kv {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.kv-label {
  color: var(--apple-text-tertiary);
  font-size: 12px;
  min-width: 76px;
}

.kv-main {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.port-alert {
  margin-top: 12px;
}

.state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
}

.intent-list {
  border: 1px solid var(--apple-border);
  border-radius: 8px;
  padding: 8px 12px;
  max-height: 360px;
  overflow: auto;
}

.intent-row {
  padding: 6px 0;
  border-bottom: 1px dashed var(--apple-bg);
}

.intent-row:last-child {
  border-bottom: none;
}

.intent-row :deep(.ant-checkbox-wrapper) {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex: 1;
}

.intent-label {
  font-size: 13px;
}

.intent-key {
  color: var(--apple-text-tertiary);
}

.apply-row {
  margin-top: 16px;
}

.gw-desc {
  margin-top: 20px;
}

/* 事件订阅 */
.subs-toolbar {
  margin-bottom: 12px;
}

.subs-group {
  border: 1px solid var(--apple-border);
  border-radius: 8px;
  margin-bottom: 12px;
  overflow: hidden;
}

.subs-group-head {
  background: var(--apple-bg);
  padding: 8px 12px;
}

.subs-items {
  padding: 8px 12px 12px;
}

.subs-item {
  padding: 6px 0;
  border-bottom: 1px dashed var(--apple-bg);
}

.subs-item:last-child {
  border-bottom: none;
}

.subs-item :deep(.ant-checkbox-wrapper) {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ev-name {
  font-size: 13px;
}

.ev-type {
  color: var(--apple-text-tertiary);
}

.ev-desc {
  margin: 4px 0 0 24px;
  color: var(--apple-text-tertiary);
  font-size: 12px;
  line-height: 1.6;
}

/* 消息记录 */
.events-toolbar {
  margin-bottom: 12px;
}

.ev-type-tag {
  white-space: normal;
  word-break: break-all;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
}

.ellipsis {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.error-block {
  padding: 8px 4px;
}

.error-title {
  font-weight: 600;
  margin-bottom: 6px;
}

.error-pre {
  margin: 0 0 6px;
  padding: 10px 12px;
  background: #fff1f0;
  border: 1px solid #ffccc7;
  border-radius: 6px;
  color: #a8071a;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 220px;
  overflow: auto;
}

/* 群管理 */
.group-loader {
  margin-bottom: 12px;
}

.group-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.group-empty {
  margin: 24px 0;
}

.group-toolbar {
  margin-bottom: 12px;
}

.blacklist {
  border: 1px solid var(--apple-border);
  border-radius: 8px;
  padding: 4px 12px;
  background: #fff;
}

.blacklist-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px 0;
  border-bottom: 1px dashed var(--apple-bg);
}

.blacklist-row:last-child {
  border-bottom: none;
}

.blacklist-row > .mono {
  min-width: 240px;
}

.join-row > .hint:last-of-type {
  margin-left: auto;
  padding-right: 8px;
}

.json-pre {
  margin: 0;
  padding: 12px 14px;
  background: var(--apple-bg);
  border: 1px solid var(--apple-border);
  border-radius: 8px;
  color: var(--apple-text);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 360px;
  overflow: auto;
}
</style>
