<template>
  <div>
    <PageHeader
      title="管理员权限"
      subtitle="超级管理员拥有全部权限；给某个管理员配了权限后，他只能做勾选范围内的事"
    >
      <template #extra>
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-alert
      type="info"
      show-icon
      style="margin-bottom: 16px"
      message="怎么理解「超级管理员」"
      description="admin 角色且没有任何权限记录 = 超级管理员，自动拥有全部权限。一旦给他配上记录，就变成受限运营。只有超管能分配权限，且不能改自己的权限（防止把自己锁死）。"
    />

    <a-row :gutter="16">
      <a-col :xs="24" :lg="10">
        <a-card size="small" title="管理员列表">
          <a-list :data-source="moderators" :loading="loading" size="small">
            <template #renderItem="{ item }">
              <a-list-item
                :class="{ active: selected && selected.user_id === item.user_id }"
                class="mod-item"
                @click="select(item)"
              >
                <a-list-item-meta>
                  <template #title>
                    <a-space>
                      <span>{{ item.username }}</span>
                      <a-tag v-if="item.super_admin" color="blue">超级管理员</a-tag>
                      <a-tag v-else color="orange">
                        受限 · {{ item.scopes.length }} 项
                      </a-tag>
                    </a-space>
                  </template>
                  <template #description>
                    <span class="muted">用户 ID {{ item.user_id }}</span>
                  </template>
                </a-list-item-meta>
                <template #actions>
                  <a-popconfirm
                    v-if="!item.super_admin"
                    title="清空权限记录后会恢复成超级管理员，确认？"
                    @confirm="reset(item)"
                  >
                    <a class="danger">恢复超管</a>
                  </a-popconfirm>
                </template>
              </a-list-item>
            </template>
          </a-list>
        </a-card>

        <a-card v-if="mine" size="small" title="我的权限" style="margin-top: 16px">
          <a-tag v-if="mine.super" color="blue">超级管理员（全部权限）</a-tag>
          <template v-else>
            <a-tag v-for="s in mine.scopes" :key="s">{{ labelOf(s) }}</a-tag>
            <div v-if="!mine.scopes.length" class="muted">当前没有任何权限</div>
          </template>
        </a-card>
      </a-col>

      <a-col :xs="24" :lg="14">
        <a-card size="small" :title="selected ? `${selected.username} 的权限` : '选择左侧管理员'">
          <a-empty v-if="!selected" description="先选一个管理员" />
          <template v-else>
            <div v-if="selected.super_admin" class="notice">
              当前是超级管理员，拥有全部权限。勾选下方任意项并保存即可把他改为受限运营。
            </div>

            <div v-for="g in groups" :key="g.name" class="group">
              <div class="group-head">
                <strong>{{ g.name }}</strong>
                <a
                  class="muted"
                  @click="toggleGroup(g)"
                >{{ allChecked(g) ? '全不选' : '全选' }}</a>
              </div>
              <a-checkbox-group v-model:value="draft" style="width: 100%">
                <a-row :gutter="[8, 8]">
                  <a-col v-for="s in g.scopes" :key="s.key" :span="12">
                    <a-checkbox :value="s.key">{{ s.label }}</a-checkbox>
                  </a-col>
                </a-row>
              </a-checkbox-group>
            </div>

            <a-space style="margin-top: 16px">
              <a-button
                type="primary"
                :loading="saving"
                :disabled="selected.user_id === myId"
                @click="save"
              >
                保存权限
              </a-button>
              <span v-if="selected.user_id === myId" class="muted">
                不能修改自己的权限，请让另一个超管操作
              </span>
            </a-space>
          </template>
        </a-card>
      </a-col>
    </a-row>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import PageHeader from '@/components/PageHeader.vue'
import { adminApi } from '@/api/admin'
import { useAuthStore } from '@/stores/auth'

const authStore = useAuthStore()

const loading = ref(false)
const saving = ref(false)
const moderators = ref([])
const groups = ref([])
const mine = ref(null)
const selected = ref(null)
const draft = ref([])

const myId = computed(() => authStore.user?.id)
const labels = computed(() => mine.value?.labels || {})

const labelOf = (key) => labels.value[key] || key

const load = async () => {
  loading.value = true
  try {
    const [mods, sc, my] = await Promise.all([
      adminApi.listModerators(),
      adminApi.moderatorScopes(),
      adminApi.myPermissions(),
    ])
    moderators.value = mods.data || []
    groups.value = sc.data?.groups || []
    mine.value = my.data || null
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const select = (item) => {
  selected.value = item
  draft.value = item.super_admin ? [] : [...item.scopes]
}

const allChecked = (g) => g.scopes.every((s) => draft.value.includes(s.key))

const toggleGroup = (g) => {
  const keys = g.scopes.map((s) => s.key)
  if (allChecked(g)) {
    draft.value = draft.value.filter((k) => !keys.includes(k))
  } else {
    draft.value = Array.from(new Set([...draft.value, ...keys]))
  }
}

const save = async () => {
  if (!selected.value) return
  saving.value = true
  try {
    await adminApi.setPermissions(selected.value.user_id, draft.value)
    message.success('已保存')
    await load()
    const refreshed = moderators.value.find((x) => x.user_id === selected.value.user_id)
    if (refreshed) select(refreshed)
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

const reset = async (item) => {
  try {
    await adminApi.resetPermissions(item.user_id)
    message.success('已恢复为超级管理员')
    await load()
  } catch (e) {
    /* ignore */
  }
}

onMounted(load)
</script>

<style scoped>
.mod-item {
  cursor: pointer;
  border-radius: 10px;
  padding-inline: 10px;
  transition: background 0.18s var(--apple-ease);
}

.mod-item:hover {
  background: #f7f9fc;
}

.active {
  background: var(--apple-blue-soft);
}

.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}

.danger {
  color: #ff4d4f;
}

.notice {
  background: #fff8e6;
  color: #8a6100;
  border-radius: 10px;
  padding: 10px 12px;
  font-size: 12.5px;
  line-height: 1.7;
  margin-bottom: 14px;
}

.group {
  margin-bottom: 16px;
}

.group-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: 13px;
}
</style>
