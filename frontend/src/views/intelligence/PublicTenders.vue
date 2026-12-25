<template>
  <section v-loading="loading" class="tenders">
    <div class="toolbar">
      <strong>公开采购公告</strong>
      <span>选择一个专题，检索全国公开信息</span>
    </div>
    <div class="choices">
      <el-button v-for="t in topics" :key="t.name" :disabled="busy"
        :type="selected === t.name ? 'primary' : 'default'" @click="choose(t.name)">
        {{ t.name }}{{ t.source?.enabled ? ' · 已订阅' : '' }}
      </el-button>
    </div>
    <template v-if="topic">
      <div class="toolbar">
        <span>相关词</span>
        <el-tag v-for="term in topic.terms" :key="term" type="info">{{ term }}</el-tag>
      </div>
      <div class="toolbar">
        <span>检索阶段</span>
        <el-radio-group v-model="stage" :disabled="busy" @change="choose(selected)">
          <el-radio-button value="" label="">全部阶段</el-radio-button>
          <el-radio-button v-for="(_, name) in guidance" :key="name" :value="name" :label="name">{{ name }}</el-radio-button>
        </el-radio-group>
      </div>
      <div class="toolbar">
        <el-button type="primary" :loading="busy" @click="search">检索公告</el-button>
        <template v-if="admin">
          <el-button :disabled="busy" @click="subscribe">
            {{ topic.source?.enabled ? '暂停订阅' : topic.source ? '恢复订阅' : '每日订阅' }}
          </el-button>
          <el-button :disabled="busy" @click="edit()">粘贴公告</el-button>
        </template>
        <span v-if="topic.source?.last_scraped_at">最近采集尝试 {{ topic.source.last_scraped_at }}</span>
      </div>
      <p>检索仅预览。阶段筛选仅作用于本次检索，每日订阅覆盖全部阶段，符合业务筛选条件且能读取正文的公告进入原始情报库。</p>
      <div class="toolbar">
        <span>手动核对</span>
        <el-link v-for="(href, label) in topic.links" :key="label" :href="href"
          target="_blank" rel="noopener noreferrer" type="primary">{{ label }} ↗</el-link>
      </div>
      <el-alert v-if="warnings.length" type="warning" :closable="false" :title="warnings.join(' ')" />
      <template v-if="results">
        <p>共 {{ results.length }} 条候选。原文路径可确定发布日期的政府采购公告限近 90 天，日期未知的公告可能已过期。请核对资格、截止时间和最新变更。</p>
        <el-table :data="results" empty-text="本次未获取匹配公告，可通过上方入口查阅原站">
          <el-table-column label="阶段与跟进建议" width="205">
            <template #default="{ row }">
              <el-tag v-if="guidance[row.stage]" type="success">{{ row.stage }}</el-tag>
              <div class="summary">{{ guidance[row.stage] || '核对采购方式和报名时间' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="公告原文" min-width="230">
            <template #default="{ row }">
              <el-link type="primary" :href="row.url" target="_blank" rel="noopener noreferrer">{{ row.title }} ↗</el-link>
              <div class="summary">{{ row.snippet }}</div>
            </template>
          </el-table-column>
          <el-table-column prop="site" label="来源" width="170" />
          <el-table-column label="发布日期" width="128">
            <template #default="{ row }">{{ row.published || '待核实' }}</template>
          </el-table-column>
          <el-table-column v-if="admin" width="100" label="操作">
            <template #default="{ row }"><el-button link type="primary" @click="edit(row)">核实收录</el-button></template>
          </el-table-column>
        </el-table>
      </template>
    </template>
    <el-dialog v-model="visible" title="收录公开公告" width="min(92vw, 640px)" append-to-body>
      <el-form label-position="top">
        <p>支持中国政府采购网、军队采购网、全国公共资源交易平台及财政部、农业农村部、国家林草局的 www 主站。</p>
        <el-form-item label="公告标题"><el-input v-model="draft.title" maxlength="250" /></el-form-item>
        <el-form-item label="原文链接（支持的官方网站的 .htm 或 .html 页面）">
          <el-input v-model="draft.url" maxlength="500" />
        </el-form-item>
        <el-form-item label="公开正文（请核对截止时间，仅粘贴公开信息）">
          <el-input v-model="draft.content" type="textarea" :rows="8" maxlength="50000" show-word-limit />
        </el-form-item>
      </el-form>
      <template #footer><el-button type="primary" :loading="busy" @click="save">收录至原始情报库</el-button></template>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../../api'
import { useAuthStore } from '../../stores/auth'

const auth = useAuthStore()
const admin = computed(() => auth.has('system.admin'))
const topics = ref([])
const selected = ref('')
const stage = ref('')
const guidance = {
  '采购意向': '确认采购单位、预计采购月份，提前安排跟进。',
  '需求征集': '优先核对反馈截止时间和公开提交渠道。',
  '预算公开': '核对项目明细，区分部门总预算与项目金额。'
}
const topic = computed(() => topics.value.find(t => t.name === selected.value))
const busy = ref(false)
const loading = ref(false)
const results = ref(null)
const warnings = ref([])
const draft = ref({})
const visible = ref(false)

function choose(name) {
  selected.value = name
  results.value = null
  warnings.value = []
}

async function load() {
  loading.value = true
  try {
    const res = await api.get('/intelligence/public-topics')
    if (res.code !== 200) return ElMessage.error(res.message || '专题读取失败')
    topics.value = res.data
    if (!topic.value && topics.value.length) choose(topics.value[0].name)
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function search() {
  busy.value = true
  choose(selected.value)
  try {
    const res = await api.longPost('/intelligence/public-search?topic=' + encodeURIComponent(selected.value) + '&stage=' + encodeURIComponent(stage.value))
    if (res.code !== 200) return ElMessage.error(res.message || '检索失败')
    warnings.value = res.data.warnings
    results.value = res.data.items
  } finally {
    busy.value = false
  }
}

async function subscribe() {
  busy.value = true
  try {
    const { source, name } = topic.value
    const res = source
      ? await api.post('/data-sources/' + source.id + '/toggle')
      : await api.post('/data-sources', {
          name: '公开采购 · ' + name, parser_type: 'public_tenders', keywords: name,
          source_type: '政府采购', region: '全国', frequency: '每日',
          collection_method: '自动采集', config: { max_detail: 20 }
        })
    if (res.code !== 200) return ElMessage.error(res.message || '订阅更新失败')
    await load()
    ElMessage.success('订阅已更新')
  } finally {
    busy.value = false
  }
}

function edit(row) {
  draft.value = { topic: selected.value, title: row?.title || '', url: row?.url || '', content: '' }
  visible.value = true
}

async function save() {
  busy.value = true
  try {
    const res = await api.post('/intelligence/public-import', draft.value)
    if (res.code !== 200) return ElMessage.error(res.message || '收录失败')
    ElMessage.success(res.message)
    visible.value = false
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.tenders { padding: 12px; color: var(--el-text-color-regular); font-size: 14px; }
.toolbar, .choices { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
.choices { display: grid; grid-template-columns: repeat(auto-fit, minmax(148px, 1fr)); }
.tenders .el-button { margin: 0; }
.tenders strong { font-size: 18px; color: var(--el-text-color-primary); }
.tenders p, .summary { color: var(--el-text-color-secondary); line-height: 1.7; }
.summary { font-size: 13px; overflow-wrap: anywhere; }
</style>
