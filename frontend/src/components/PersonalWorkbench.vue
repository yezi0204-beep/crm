<template>
  <section class="desk" v-loading="loading" aria-label="我的工作台">
    <header>
      <strong>我的工作台</strong>
      <el-button text size="small" @click="load">刷新</el-button>
      <div class="links">
        <el-button v-if="duties.includes('sales')" link type="primary" @click="router.push('/business')">商机跟进</el-button>
        <el-button v-if="duties.includes('project')" link type="primary" @click="router.push('/projects?managed=1')">我管理的商机项目 ({{ projectCount }})</el-button>
        <el-button v-if="duties.includes('finance')" link type="primary" @click="router.push('/receivables')">两金明细</el-button>
        <el-button link type="primary" @click="router.push('/alerts')">全部预警</el-button>
      </div>
    </header>
    <el-alert v-if="failed" title="待办加载失败，请刷新重试" type="warning" :closable="false" />
    <template v-else>
      <nav aria-label="按职责筛选">
        <button v-for="d in options" :key="d" :aria-pressed="active === d" @click="active = d">
          {{ labels[d] }} <b>{{ byDuty(d).length }}</b>
        </button>
      </nav>
      <div v-if="!filtered.length && !loading" class="empty">当前范围暂无待办</div>
      <button class="task" v-for="item in visible" :key="item.id" @click="router.push({path:item.path, query:item.query})">
        <span class="date" :class="{late: overdue(item.due)}">{{ overdue(item.due) ? '已过期 · ' : '' }}{{ item.due || '待审批' }}</span>
        <strong>{{ item.title }}</strong>
        <span class="detail">{{ item.detail }}</span>
        <span class="tags"><small v-for="d in item.duties" :key="d">{{ labels[d] }}</small></span>
        <span class="arrow">查看 →</span>
      </button>
      <footer v-if="filtered.length > size || duties.length > 1">
        <span>{{ duties.length > 1 ? '同一事项在全部待办中只计一次' : '' }}</span>
        <el-pagination v-if="filtered.length > size" small layout="prev, pager, next" :total="filtered.length" :page-size="size" v-model:current-page="page" />
      </footer>
    </template>
  </section>
  <SalesWatch v-if="isSales" v-show="active === 'all' || active === 'sales'" />
</template>

<script setup>
import SalesWatch from './SalesWatch.vue'
import { ref, computed, watch, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import api from '../api'

const router = useRouter()
const labels = {all:'全部待办', sales:'销售', project:'项目管理', finance:'财务', management:'管理'}
const tasks = ref([])
const duties = ref([])
const isSales = ref(false)
const active = ref('all')
const projectCount = ref(0)
const page = ref(1)
const size = 5
const loading = ref(false)
const failed = ref(false)
const options = computed(() => Object.keys(labels).filter(d => d === 'all' || duties.value.includes(d)))
const byDuty = d => d === 'all' ? tasks.value : tasks.value.filter(t => t.duties.includes(d))
const filtered = computed(() => byDuty(active.value))
const visible = computed(() => filtered.value.slice((page.value-1)*size, page.value*size))
watch(active, () => { page.value = 1 })
const overdue = due => {
  const today = new Date()
  const iso = [today.getFullYear(), String(today.getMonth()+1).padStart(2,'0'), String(today.getDate()).padStart(2,'0')].join('-')
  return due && due < iso.slice(0,due.length)
}
const load = async () => {
  if (loading.value) return
  loading.value = true
  try {
    const res = await api.get('/dashboard/workbench')
    if (res.code !== 200) throw new Error()
    isSales.value = res.data.is_sales
    duties.value = res.data.duties
    projectCount.value = res.data.project_count
    const rank = t => overdue(t.due) ? 0 : t.due ? 2 : 1
    tasks.value = res.data.tasks.sort((a,b) => rank(a)-rank(b) || a.due.localeCompare(b.due))
    if (!options.value.includes(active.value)) active.value = 'all'
    page.value = 1
    failed.value = false
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<style scoped>
.desk { padding: 18px 22px; border: 1px solid var(--el-border-color-lighter); border-radius: 14px; background: var(--el-bg-color); color: var(--el-text-color-primary); }
header,nav,footer,.links,.tags { display:flex; align-items:center; gap:8px; flex-wrap:wrap }
header strong {font-size:18px}
.links {margin-left:auto}
nav {margin:14px 0 8px}
button {font:inherit; color:inherit; cursor:pointer; border:0; background:transparent}
nav button {padding:7px 12px; border-radius:8px; font-size:14px}
nav b {margin-left:5px; font-variant-numeric:tabular-nums}
nav button[aria-pressed=true],.task:hover {background:var(--el-color-primary-light-9);color:var(--el-color-primary)}
.task {display:grid;width:100%;grid-template-columns:145px 112px 1fr auto 60px;align-items:center;gap:12px;text-align:left;padding:12px 6px;border-top:1px solid var(--el-border-color-lighter);font-size:14px}
.detail {overflow-wrap:anywhere}
.date,.empty,footer {color:var(--el-text-color-secondary);font-size:13px}
.late {color:var(--el-color-danger)}
.tags small {background:var(--el-fill-color-light);border-radius:5px;padding:3px 7px}
.arrow {color:var(--el-color-primary);text-align:right}
footer {justify-content:space-between;margin-top:8px}
.empty {padding:16px;text-align:center}
@media(max-width:900px){
 .desk {padding:14px}
 .links {width:100%;margin:0}
 .task {grid-template-columns:1fr auto;gap:6px}
 .detail {grid-column:1/-1}
}
</style>
