<template>
  <section class="watch" v-loading="busy" aria-label="销售商机预警">
    <header>
      <strong>销售商机预警</strong>
      <el-button link type="primary" :disabled="!!error" @click="openSettings">重点客户订阅 · {{ data.selected.length }}</el-button>
      <el-button link @click="load">刷新</el-button>
    </header>
    <el-alert v-if="error" type="warning" :title="error" :closable="false" />
    <template v-else>
      <nav>
        <button v-for="(label, key) in tabs" :key="key" :aria-pressed="tab === key"
          @click="tab = key; page = 1">{{ label }} · {{ groups[key].length }}</button>
      </nav>
      <p>优先展示近期截止、重点客户和今明两月采购项目。时间从公告正文提取，请以最新原文为准。</p>
      <div v-if="!list.length && !busy" class="empty">
        暂无匹配项目。可订阅重点客户，或请管理员在公开商机中启用专题采集。
      </div>
      <button class="row" v-for="item in list.slice((page-1)*5, page*5)" :key="item.id" @click="detail = item">
        <span :class="{urgent: !item.expired && item.days <= 3}">{{ timing(item) }}</span>
        <span><b>{{ item.title }}</b><small>{{ item.buyer || '采购单位待确认' }} · {{ item.stage }} · {{ item.date }}</small></span>
        <span><el-tag v-for="r in item.reasons" :key="r" size="small" type="info">{{ r }}</el-tag></span>
        <span class="link">时间线 ({{ item.history.length }}) →</span>
      </button>
      <footer>
        <small>近一年内最近收录的 1000 条公开专题公告 · 按采购单位和项目名称或编号关联</small>
        <el-pagination v-if="list.length > 5" small layout="prev, pager, next" :total="list.length" :page-size="5" v-model:current-page="page" />
      </footer>
    </template>
    <el-dialog v-model="settings" title="订阅重点客户" width="min(92vw,520px)" append-to-body>
      <p>按采购单位名称或公告标题匹配当前账号可见的客户。订阅仅影响自己的预警排序。</p>
      <el-select v-model="draft" multiple filterable clearable placeholder="输入客户名称" style="width:100%">
        <el-option v-for="c in data.customers" :key="c.id" :label="c.name" :value="c.id" />
      </el-select>
      <template #footer><el-button @click="settings=false">取消</el-button><el-button type="primary" :loading="busy" @click="save">保存订阅</el-button></template>
    </el-dialog>
    <el-drawer :model-value="!!detail" title="项目跟踪" size="min(94vw,540px)" append-to-body @close="detail=null">
      <template v-if="detail">
        <h3>{{ detail.title }}</h3>
        <p>{{ detail.buyer || '采购单位待确认' }}</p>
        <el-alert :closable="false" :title="detail.expired ? '已过截止时间，查看最新变更公告' : advice[detail.stage]" />
        <p>仅显示已收录的节点，自动关联需核对原文。缺少发布日期时显示收录日期。</p>
        <el-timeline>
          <el-timeline-item v-for="event in detail.history" :key="event.id" :timestamp="event.date" placement="top" type="primary">
            <b>{{ event.stage }}</b> · {{ timing(event) }}
            <p v-if="event.number">项目编号 {{ event.number }}</p>
            <p v-if="event.deadline">截止 {{ event.deadline }}</p>
            <p><el-link :href="event.url" target="_blank" rel="noopener noreferrer" type="primary">{{ event.title }} ↗</el-link></p>
          </el-timeline-item>
        </el-timeline>
      </template>
    </el-drawer>
  </section>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const data = ref({selected: [], customers: [], projects: []})
const busy = ref(false)
const error = ref('')
const settings = ref(false)
const draft = ref([])
const detail = ref(null)
const page = ref(1)
const tab = ref('active')
const tabs = {active:'优先跟进', watched:'重点客户', soon:'近期采购', feedback:'需求反馈', history:'已截止'}
const advice = {预算公开:'核对项目支出明细，记录采购单位。', 采购意向:'确认预计采购月份，安排下一次客户跟进。',
  需求征集:'确认反馈截止时间，使用公告指定渠道提交意见。', 正式招标:'核对报名资格、文件领取方式及投标截止时间。'}
const groups = computed(() => {
  const active = data.value.projects.filter(p => !p.expired)
  return {active, watched:active.filter(p => p.reasons.includes('重点客户')),
    soon:active.filter(p => [0,1].includes(p.months)), feedback:active.filter(p => p.stage === '需求征集'),
    history:data.value.projects.filter(p => p.expired)}
})
const list = computed(() => groups.value[tab.value])
function timing(item) {
  if (item.expired) return '已截止'
  if (item.deadline) {
    const label = item.stage === '需求征集' ? '反馈' : '投标'
    return item.days ? label + '剩 ' + item.days + ' 天' : label + '今天截止 ' + item.deadline.slice(11)
  }
  if (item.expected) return '预计 ' + item.expected + (item.months < 0 ? ' · 待复核' : '')
  return '时间待核实'
}
const path = '/dashboard/sales-watch'
async function load() {
  if (busy.value) return
  busy.value = true
  try {
    const res = await api.get(path)
    if (res.code !== 200) throw new Error()
    data.value = res.data
    error.value = ''
    page.value = 1
  } catch {
    error.value = '商机预警加载失败，请刷新重试'
  } finally {
    busy.value = false
  }
}
function openSettings() {
  draft.value = [...data.value.selected]
  settings.value = true
}
async function save() {
  busy.value = true
  try {
    const res = await api.put(path, {ids:draft.value})
    if (res.code !== 200) throw new Error(res.message)
    settings.value = false
    ElMessage.success('已更新重点客户')
  } catch (e) {
    ElMessage.error(e.message || '保存失败')
    return
  } finally {
    busy.value = false
  }
  await load()
}
let timer
onMounted(() => {
  load()
  timer = setInterval(() => {
    if (!document.hidden && !settings.value && !detail.value && page.value === 1) load()
  }, 15 * 60 * 1000)
})
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.watch { padding:18px 22px; border:1px solid var(--el-border-color-lighter); border-radius:14px; background:var(--el-bg-color); color:var(--el-text-color-primary) }
header,nav,footer { display:flex; flex-wrap:wrap; align-items:center; gap:10px }
header strong { font-size:18px; margin-right:auto }
nav,footer { margin-top:14px }
footer { justify-content:space-between }
button { cursor:pointer; font:inherit; color:inherit; background:transparent; border:0; text-align:left }
nav button { padding:7px 10px; border-radius:6px; font-size:14px }
nav button[aria-pressed=true],.row:hover { background:var(--el-color-primary-light-9) }
nav button[aria-pressed=true],.link { color:var(--el-color-primary) }
.row { display:grid; grid-template-columns:150px 1fr 190px 115px; gap:12px; align-items:center; width:100%; border-top:1px solid var(--el-border-color-lighter); padding:14px 4px; font-size:14px }
small,.watch p { display:block; color:var(--el-text-color-secondary); font-size:13px; line-height:1.7 }
.urgent { color:var(--el-color-danger); font-weight:600 }
.el-tag { margin:2px }
@media(max-width:960px){.row{grid-template-columns:1fr}}
</style>
