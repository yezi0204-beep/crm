<template>
  <div class="alerts-container">
    <div class="page-header">
      <h2>预警通知</h2>
      <p class="subtitle">跟踪线索首跟、商机复查、预计成交、验收和待回款事项</p>
    </div>

    <div class="alert-stats">
      <div class="stat-card business">
        <div class="stat-icon">🎯</div>
        <div class="stat-info">
          <div class="stat-value">{{ businessCount }}</div>
          <div class="stat-label">商机预警</div>
        </div>
      </div>
      <div class="stat-card acceptance">
        <div class="stat-icon">✅</div>
        <div class="stat-info">
          <div class="stat-value">{{ acceptanceCount }}</div>
          <div class="stat-label">验收预警</div>
        </div>
      </div>
      <div class="stat-card payment">
        <div class="stat-icon">💰</div>
        <div class="stat-info">
          <div class="stat-value">{{ paymentCount }}</div>
          <div class="stat-label">回款预警</div>
        </div>
      </div>
    </div>

    <div class="alert-tabs">
      <el-tabs v-model="activeTab" class="alert-tabs-wrapper">
        <el-tab-pane label="全部" name="all">
          <div class="alert-list">
            <div 
              v-for="alert in allAlerts" 
              :key="alert.id" 
              class="alert-item"
              :class="alert.type"
            >
              <div class="alert-icon">{{ getAlertIcon(alert.type) }}</div>
              <div class="alert-content">
                <div class="alert-title">{{ alert.title }}</div>
                <div class="alert-detail">{{ alert.detail }}</div>
                <div class="alert-meta">
                  <span class="meta-item">负责人: {{ alert.owner }}</span>
                  <span class="meta-item">到期日期: {{ formatDueDate(alert.due_date) }}</span>
                  <span class="meta-item" v-if="alert.amount > 0">待回款: {{ alert.amount }}元</span>
                </div>
              </div>
              <div style="max-width:240px">
                <div v-if="alert.history?.length">{{ alert.history[0].user_id }} · {{ alert.history[0].content }}</div>
                <div v-if="alert.history?.[0]?.next_plan">下次跟进 {{ alert.history[0].next_plan }}</div>
                <el-button link type="primary" @click="openAction(alert)">处理记录</el-button>
              </div>
              <div class="alert-days">
                <span :class="getDaysClass(alert.due_date)">{{ getDaysLeft(alert.due_date) }}</span>
              </div>
            </div>
          </div>
          <div class="empty-state" v-if="!loading && allAlerts.length === 0">
            <div class="empty-icon">🎉</div>
            <p>暂无预警通知</p>
          </div>
        </el-tab-pane>
        <el-tab-pane label="商机预警" name="business">
          <div class="alert-list">
            <div 
              v-for="alert in businessAlerts" 
              :key="alert.id" 
              class="alert-item business"
            >
              <div class="alert-icon">🎯</div>
              <div class="alert-content">
                <div class="alert-title">{{ alert.title }}</div>
                <div class="alert-detail">{{ alert.detail }}</div>
                <div class="alert-meta">
                  <span class="meta-item">负责人: {{ alert.owner }}</span>
                  <span class="meta-item">到期日期: {{ formatDueDate(alert.due_date) }}</span>
                </div>
              </div>
              <div style="max-width:240px">
                <div v-if="alert.history?.length">{{ alert.history[0].user_id }} · {{ alert.history[0].content }}</div>
                <div v-if="alert.history?.[0]?.next_plan">下次跟进 {{ alert.history[0].next_plan }}</div>
                <el-button link type="primary" @click="openAction(alert)">处理记录</el-button>
              </div>
              <div class="alert-days">
                <span :class="getDaysClass(alert.due_date)">{{ getDaysLeft(alert.due_date) }}</span>
              </div>
            </div>
          </div>
          <div class="empty-state" v-if="!loading && businessAlerts.length === 0">
            <div class="empty-icon">🎉</div>
            <p>暂无商机预警</p>
          </div>
        </el-tab-pane>
        <el-tab-pane label="验收预警" name="acceptance">
          <div class="alert-list">
            <div 
              v-for="alert in acceptanceAlerts" 
              :key="alert.id" 
              class="alert-item acceptance"
            >
              <div class="alert-icon">✅</div>
              <div class="alert-content">
                <div class="alert-title">{{ alert.title }}</div>
                <div class="alert-detail">{{ alert.detail }}</div>
                <div class="alert-meta">
                  <span class="meta-item">负责人: {{ alert.owner }}</span>
                  <span class="meta-item">到期日期: {{ formatDueDate(alert.due_date) }}</span>
                </div>
              </div>
              <div style="max-width:240px">
                <div v-if="alert.history?.length">{{ alert.history[0].user_id }} · {{ alert.history[0].content }}</div>
                <div v-if="alert.history?.[0]?.next_plan">下次跟进 {{ alert.history[0].next_plan }}</div>
                <el-button link type="primary" @click="openAction(alert)">处理记录</el-button>
              </div>
              <div class="alert-days">
                <span :class="getDaysClass(alert.due_date)">{{ getDaysLeft(alert.due_date) }}</span>
              </div>
            </div>
          </div>
          <div class="empty-state" v-if="!loading && acceptanceAlerts.length === 0">
            <div class="empty-icon">🎉</div>
            <p>暂无验收预警</p>
          </div>
        </el-tab-pane>
        <el-tab-pane label="回款预警" name="payment">
          <div class="alert-list">
            <div 
              v-for="alert in paymentAlerts" 
              :key="alert.id" 
              class="alert-item payment"
            >
              <div class="alert-icon">💰</div>
              <div class="alert-content">
                <div class="alert-title">{{ alert.title }}</div>
                <div class="alert-detail">{{ alert.detail }}</div>
                <div class="alert-meta">
                  <span class="meta-item">负责人: {{ alert.owner }}</span>
                  <span class="meta-item">到期日期: {{ formatDueDate(alert.due_date) }}</span>
                  <span class="meta-item">待回款: {{ alert.amount }}元</span>
                </div>
              </div>
              <div style="max-width:240px">
                <div v-if="alert.history?.length">{{ alert.history[0].user_id }} · {{ alert.history[0].content }}</div>
                <div v-if="alert.history?.[0]?.next_plan">下次跟进 {{ alert.history[0].next_plan }}</div>
                <el-button link type="primary" @click="openAction(alert)">处理记录</el-button>
              </div>
              <div class="alert-days">
                <span :class="getDaysClass(alert.due_date)">{{ getDaysLeft(alert.due_date) }}</span>
              </div>
            </div>
          </div>
          <div class="empty-state" v-if="!loading && paymentAlerts.length === 0">
            <div class="empty-icon">🎉</div>
            <p>暂无回款预警</p>
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>
  </div>
  <el-dialog v-model="showAction" title="预警处理" width="min(520px, 95vw)">
    <p>{{ selected?.detail }}</p>
    <el-radio-group v-model="form.action">
      <el-radio-button v-for="v in ['认领','跟进','延期']" :key="v" :label="v">{{ v }}</el-radio-button>
    </el-radio-group>
    <el-input v-model="form.note" type="textarea" maxlength="400" placeholder="跟进结果、下一步或延期原因" style="margin:12px 0" />
    <el-date-picker v-model="form.next" value-format="YYYY-MM-DD" placeholder="下次跟进日期" />
    <p>处理记录不会修改业务到期日。完成对应业务后，提醒自动消失。</p>
    <p v-for="(log,i) in selected?.history" :key="i">{{ log.log_time }} · {{ log.user_id }} · {{ log.content }} {{ log.next_plan }}</p>
    <template #footer><el-button type="primary" :loading="saving" @click="submitAction">保存处理记录</el-button></template>
  </el-dialog>
</template>

<script setup>
import { useRoute } from 'vue-router'
const route = useRoute()
import { ref, computed, onMounted, onUnmounted } from 'vue'
import api from '../api'
import { ElMessage } from 'element-plus'

const selected = ref(null)
const saving = ref(false)
const showAction = ref(false)
const form = ref({})
const openAction = alert => {
  selected.value = alert
  form.value = {id: alert.id, action: '跟进', note: '', next: ''}
  showAction.value = true
}
const submitAction = async () => {
  saving.value = true
  try {
    const res = await api.post('/alerts/actions', form.value)
    if (res.code !== 200) return ElMessage.error(res.message)
    showAction.value = false
    await fetchAlerts()
  } catch (e) {
    ElMessage.error(e.message || '保存失败')
  } finally {
    saving.value = false
  }
}
const loading = ref(false)
const alerts = ref([])
const activeTab = ref('all')

const businessAlerts = computed(() => alerts.value.filter(a => a.type === 'business'))
const acceptanceAlerts = computed(() => alerts.value.filter(a => a.type === 'acceptance'))
const paymentAlerts = computed(() => alerts.value.filter(a => a.type === 'payment'))
const allAlerts = computed(() => alerts.value)

const businessCount = computed(() => businessAlerts.value.length)
const acceptanceCount = computed(() => acceptanceAlerts.value.length)
const paymentCount = computed(() => paymentAlerts.value.length)

const fetchAlerts = async () => {
  loading.value = true
  try {
    const response = await api.get('/alerts')
    if (response.code === 200) {
      alerts.value = response.data.alerts || []
    } else {
      ElMessage.error(response.message || '获取预警失败')
    }
  } catch (error) {
    ElMessage.error('获取预警失败，请重试')
  } finally {
    loading.value = false
  }
}

const getAlertIcon = (type) => {
  const icons = {
    'business': '🎯',
    'acceptance': '✅',
    'payment': '💰'
  }
  return icons[type] || '🔔'
}

const formatDueDate = (dueDate) => {
  if (!dueDate) return ''
  // 截取前10位，兼容 YYYY-MM-DD 与 ISO datetime（含时分秒/时区）格式
  return dueDate.length >= 10 ? dueDate.substring(0, 10) : dueDate
}

const getDaysLeft = (dueDate) => {
  const today = new Date()
  const due = dueDate.length === 7
    ? new Date(Number(dueDate.slice(0,4)), Number(dueDate.slice(5)), 0)
    : new Date(dueDate + 'T00:00:00')
  today.setHours(0,0,0,0)
  const diff = Math.ceil((due - today) / (1000 * 60 * 60 * 24))
  if (diff < 0) return '已过期'
  if (diff === 0) return '今天到期'
  if (diff === 1) return '明天到期'
  return `${diff}天后到期`
}

const getDaysClass = (dueDate) => {
  const today = new Date()
  const due = dueDate.length === 7
    ? new Date(Number(dueDate.slice(0,4)), Number(dueDate.slice(5)), 0)
    : new Date(dueDate + 'T00:00:00')
  today.setHours(0,0,0,0)
  const diff = Math.ceil((due - today) / (1000 * 60 * 60 * 24))
  if (diff < 0) return 'overdue'
  if (diff <= 2) return 'urgent'
  if (diff <= 5) return 'warning'
  return 'normal'
}

let refreshInterval = null

onMounted(() => {
  fetchAlerts().then(() => {
    const task = alerts.value.find(item => item.id === route.query.task)
    if (task) openAction(task)
    else if (route.query.task) ElMessage.info('该事项已处理或已不在预警范围内')
  })
  refreshInterval = setInterval(fetchAlerts, 30000)
})

onUnmounted(() => {
  if (refreshInterval) {
    clearInterval(refreshInterval)
  }
})
</script>

<style scoped>
.page-header {
  margin-bottom: 16px;
}

.page-header h2 {
  font-size: 20px;
  font-weight: 600;
  color: #334155;
  margin: 0 0 8px 0;
}

.page-header .subtitle {
  font-size: 13px;
  color: #94a3b8;
  margin: 0;
}

.alert-stats {
  display: flex;
  gap: 16px;
  margin-bottom: 16px;
}

.stat-card {
  flex: 1;
  background: #fff;
  border-radius: 10px;
  padding: 16px;
  display: flex;
  align-items: center;
  gap: 12px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.06);
  border-left: 4px solid;
}

.stat-card.business {
  border-left-color: #4ecdc4;
}

.stat-card.acceptance {
  border-left-color: #f59e0b;
}

.stat-card.payment {
  border-left-color: #ef4444;
}

.stat-icon {
  font-size: 28px;
}

.stat-info {
  flex: 1;
}

.stat-value {
  font-size: 24px;
  font-weight: 700;
  color: #334155;
}

.stat-label {
  font-size: 13px;
  color: #94a3b8;
  margin-top: 4px;
}

.alert-tabs-wrapper {
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.06);
  overflow: hidden;
}

.alert-list {
  padding: 16px;
}

.alert-item {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 14px;
  margin-bottom: 10px;
  background: #f8fafc;
  border-radius: 8px;
  border-left: 4px solid;
  transition: all 0.2s ease;
}

.alert-item:hover {
  background: #fff;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08);
}

.alert-item.business {
  border-left-color: #4ecdc4;
}

.alert-item.acceptance {
  border-left-color: #f59e0b;
}

.alert-item.payment {
  border-left-color: #ef4444;
}

.alert-icon {
  font-size: 22px;
  flex-shrink: 0;
}

.alert-content {
  flex: 1;
}

.alert-title {
  font-size: 14px;
  font-weight: 600;
  color: #334155;
  margin-bottom: 6px;
}

.alert-detail {
  font-size: 13px;
  color: #64748b;
  margin-bottom: 8px;
  line-height: 1.5;
}

.alert-meta {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
}

.meta-item {
  font-size: 12px;
  color: #94a3b8;
}

.alert-days {
  flex-shrink: 0;
}

.alert-days span {
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 12px;
  font-weight: 500;
}

.alert-days span.overdue {
  background: #fee2e2;
  color: #dc2626;
}

.alert-days span.urgent {
  background: #fed7aa;
  color: #ea580c;
}

.alert-days span.warning {
  background: #fef3c7;
  color: #d97706;
}

.alert-days span.normal {
  background: #d1fae5;
  color: #059669;
}

.empty-state {
  text-align: center;
  padding: 60px 20px;
}

.empty-icon {
  font-size: 48px;
  margin-bottom: 16px;
}

.empty-state p {
  color: #94a3b8;
  font-size: 14px;
}
</style>
