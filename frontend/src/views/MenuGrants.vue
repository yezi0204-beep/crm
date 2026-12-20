<template>
  <div class="menu-grants-page">
    <div class="page-header">
      <div>
        <h2>🔐 菜单目录授权</h2>
        <p>应用中心主任可为指定用户单独开放某个功能菜单（目录）的访问权限，无需调整其角色。</p>
      </div>
    </div>

    <div class="grant-card">
      <div class="grant-form">
        <span class="form-label">选择用户</span>
        <el-select
          v-model="selectedUser"
          filterable
          clearable
          placeholder="搜索姓名或用户名"
          style="width: 280px"
          @change="loadUserGrants"
        >
          <el-option
            v-for="u in users"
            :key="u.username"
            :label="`${u.name || u.username}（${u.username}${u.department ? ' · ' + u.department : ''}）`"
            :value="u.username"
          />
        </el-select>
        <template v-if="selectedUser">
          <el-button type="primary" :loading="saving" :disabled="!ready || !catalog.length" @click="saveGrants">保存授权</el-button>
          <el-button :disabled="!ready || saving" @click="clearAll">全部撤销</el-button>
        </template>
      </div>

      <div v-if="selectedUser" v-loading="loading" class="menu-grid">
        <div
          v-for="m in catalog"
          :key="m.key"
          :class="['menu-card', { checked: checked.includes(m.key) }]"
          @click="toggle(m.key)"
        >
          <el-checkbox :model-value="checked.includes(m.key)" @click.stop @change="toggle(m.key)" />
          <div class="menu-info">
            <div class="menu-label">{{ m.label }}</div>
            <div class="menu-path">{{ m.path }}</div>
          </div>
          <div v-if="checked.includes(m.key) && m.scope_options" class="scope-select" @click.stop>
            <el-select v-model="scopes[m.key]" size="small" style="width: 116px">
              <el-option v-for="o in m.scope_options" :key="o.value" :label="o.label" :value="o.value" />
            </el-select>
          </div>
          <el-tag v-if="hasByRole(m.key)" size="small" type="success" effect="plain">角色已含</el-tag>
        </div>
      </div>
      <div v-else class="empty-tip">请先选择要授权的用户</div>
    </div>

    <div class="list-card" v-if="grantList.length">
      <div class="list-title">已授权用户（{{ grantList.length }}）</div>
      <el-table :data="grantList" stripe size="small">
        <el-table-column label="用户" min-width="160">
          <template #default="{ row }">{{ row.name }}（{{ row.username }}）</template>
        </el-table-column>
        <el-table-column prop="department" label="部门" width="120" />
        <el-table-column label="已开放菜单" min-width="320">
          <template #default="{ row }">
            <el-tag v-for="m in row.menus" :key="m.menu_key" size="small" style="margin: 2px 4px 2px 0">
              {{ m.label }}{{ m.scope === 'all' ? '（所有人数据）' : '' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="selectedUser = row.username; loadUserGrants()">编辑</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const users = ref([])
const catalog = ref([])
const selectedUser = ref('')
const checked = ref([])
const scopes = ref({})
const roleMenus = ref([])
const loading = ref(false)
const saving = ref(false)
const grantList = ref([])

const hasByRole = (key) => roleMenus.value.includes(key)

const toggle = (key) => {
  const i = checked.value.indexOf(key)
  if (i === -1) {
    checked.value.push(key)
    const m = catalog.value.find(x => x.key === key)
    if (m && m.scope_options && !scopes.value[key]) scopes.value[key] = 'self'
  } else {
    checked.value.splice(i, 1)
  }
}

const fetchUsers = async () => {
  const res = await api.get('/users')
  if (res.code === 200) users.value = res.data
}

const fetchCatalog = async () => {
  const res = await api.get('/menu-grants/catalog')
  if (res.code === 200) catalog.value = res.data
  else ElMessage.error(res.message || '获取菜单目录失败')
}

const fetchGrants = async () => {
  const res = await api.get('/menu-grants')
  if (res.code === 200) grantList.value = res.data
}

let loadVersion = 0
const ready = ref(false)
const loadUserGrants = async () => {
  const version = ++loadVersion
  ready.value = false
  loading.value = false
  checked.value = []
  scopes.value = {}
  roleMenus.value = []
  if (!selectedUser.value) return
  loading.value = true
  try {
    const res = await api.get(`/menu-grants/${selectedUser.value}`)
    if (version !== loadVersion) return
    if (res.code === 200) {
      ready.value = true
      checked.value = [...(res.data.granted || [])]
      scopes.value = { ...(res.data.scopes || {}) }
      roleMenus.value = [...(res.data.role_menus || [])]
    } else ElMessage.error(res.message || '获取授权失败')
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

const saveGrants = async () => {
  if (!selectedUser.value || !ready.value || saving.value) return
  saving.value = true
  try {
    const payloadScopes = {}
    checked.value.forEach(k => { if (catalog.value.some(m => m.key === k && m.scope_options) && scopes.value[k]) payloadScopes[k] = scopes.value[k] })
    const res = await api.put(`/menu-grants/${selectedUser.value}`, {
      menus: checked.value,
      scopes: payloadScopes,
    })
    if (res.code === 200) {
      ElMessage.success('授权已保存，用户刷新页面或重新登录后生效')
      await fetchGrants()
    } else {
      ElMessage.error(res.message || '保存失败')
    }
  } finally {
    saving.value = false
  }
}

const clearAll = async () => {
  checked.value = []
  scopes.value = {}
  await saveGrants()
}

onMounted(async () => {
  await Promise.all([fetchUsers(), fetchCatalog(), fetchGrants()])
})
</script>

<style scoped>
.menu-grants-page { padding: 4px; }
.page-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 16px; }
.page-header h2 { margin: 0 0 6px; font-size: 20px; color: #1f2937; }
.page-header p { margin: 0; font-size: 13px; color: #6b7280; }

.grant-card, .list-card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 16px;
}
.grant-form { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.form-label { font-size: 13px; color: #374151; font-weight: 500; }

.menu-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 10px;
  margin-top: 16px;
}
.menu-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  cursor: pointer;
  transition: all .15s;
  background: #fff;
}
.menu-card:hover { border-color: #c7d2fe; background: #f8faff; }
.menu-card.checked { border-color: #6366f1; background: #eef2ff; }
.menu-info { flex: 1; min-width: 0; }
.menu-label { font-size: 13px; color: #1f2937; font-weight: 500; }
.menu-path { font-size: 11px; color: #9ca3af; margin-top: 2px; }
.empty-tip { margin-top: 20px; text-align: center; color: #9ca3af; font-size: 13px; }

.list-card .list-title { font-size: 14px; font-weight: 600; color: #374151; margin-bottom: 10px; }
</style>
