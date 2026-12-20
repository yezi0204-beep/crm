<template>
  <div class="qa-page">
    <!-- 左侧会话栏 -->
    <aside class="sidebar">
      <div class="sidebar-head">
        <button class="new-chat-btn" :disabled="isLoading" @click="newChat">
          <span class="plus">＋</span> 新对话
        </button>
      </div>

      <div class="mode-switch">
        <div
          v-for="m in chatModes" :key="m.key"
          :class="['mode-item', { active: mode === m.key && activeView === 'chat' }]"
          @click="switchMode(m.key)"
        >
          <span>{{ m.icon }}</span><span>{{ m.label }}</span>
        </div>
      </div>

      <div class="conv-list">
        <template v-for="[group, list] in convGroups" :key="group">
          <div class="conv-group-title">{{ group }}</div>
          <div
            v-for="c in list" :key="c.id"
            :class="['conv-item', { active: c.id === activeConvId && activeView === 'chat' }]"
            @click="activateConv(c.id)"
          >
            <span class="conv-name">{{ c.title || '新对话' }}</span>
            <span class="conv-actions" @click.stop>
              <span class="conv-act" title="重命名" @click="renameConv(c)">✎</span>
              <span class="conv-act" title="删除" @click="deleteConv(c)">🗑</span>
            </span>
          </div>
        </template>
        <div v-if="!convGroups.length" class="conv-empty">暂无对话</div>
      </div>

      <div class="sidebar-foot">
        <div class="foot-item" :class="{ active: activeView === 'decision' }" @click="openDecision">
          <span>🎯</span><span>智能决策</span>
        </div>
        <div class="foot-tip">数据实时查询 · 内置大模型</div>
      </div>
    </aside>

    <!-- 右侧主区 -->
    <main class="main">
      <header class="main-head">
        <span class="main-title">{{ activeView === 'decision' ? '智能决策' : (activeConv?.title || '新对话') }}</span>
        <span class="main-badge" v-if="activeView === 'chat'">{{ modeLabel }}</span>
      </header>

      <!-- 对话视图 -->
      <template v-if="activeView === 'chat'">
        <div class="chat-scroll" ref="chatContainer">
          <!-- 空态欢迎页 -->
          <div v-if="!messages.length" class="welcome">
            <div class="welcome-logo">🤖</div>
            <h1>{{ mode === 'qa' ? '有什么可以帮您？' : '今天想记录点什么？' }}</h1>
            <p class="welcome-sub">
              {{ mode === 'qa' ? '可以查询客户、商机、合同、回款等数据，也可以让它帮你分析' : '用一句话描述跟进、拜访或商机进展，自动识别并录入 CRM' }}
            </p>
            <div class="suggest-grid">
              <div v-for="q in quickQuestions" :key="q" class="suggest-card" @click="askQuickQuestion(q)">
                <span class="suggest-icon">{{ mode === 'qa' ? '💡' : '📝' }}</span>
                <span class="suggest-text">{{ q }}</span>
              </div>
            </div>
          </div>

          <!-- 消息流 -->
          <div v-else class="msg-list">
            <div
              v-for="msg in messages" :key="msg.id"
              :class="['msg-row', msg.role === 'user' ? 'is-user' : 'is-assistant']"
            >
              <div v-if="msg.role !== 'user'" class="msg-avatar">🤖</div>
              <div class="msg-body">
                <template v-if="msg.type === 'text'">
                  <!-- 深度思考过程 -->
                  <div v-if="msg.role === 'assistant' && msg.thinking && msg.thinking.length" class="thinking-panel">
                    <div class="thinking-head" @click="msg.thinkingOpen = !msg.thinkingOpen">
                      <span class="thinking-title">
                        <span class="thinking-dot" :class="{ active: msg.streaming }"></span>
                        {{ msg.streaming ? '正在思考…' : '深度思考过程' }}
                      </span>
                      <span class="thinking-toggle">{{ msg.thinkingOpen ? '收起 ▴' : '展开 ▾' }}</span>
                    </div>
                    <div v-if="msg.thinkingOpen" class="thinking-body">
                      <div v-for="(t, ti) in msg.thinking" :key="ti" class="thinking-line">{{ t.text }}</div>
                    </div>
                  </div>

                  <div :class="['msg-text', { 'md-body': msg.role === 'assistant' }]">
                    <template v-if="msg.role === 'assistant'">
                      <div v-if="msg.content" v-html="renderMarkdown(msg.content)"></div>
                      <span v-if="msg.streaming" class="stream-cursor"></span>
                    </template>
                    <template v-else>{{ msg.content }}</template>
                  </div>

                  <div class="msg-actions" v-if="msg.role === 'assistant' && !msg.streaming && msg.content">
                    <span class="msg-action" @click="copyMessage(msg)">📋 复制</span>
                    <span class="msg-action" :class="{ disabled: isLoading }" @click="regenerate(msg)">🔄 重新生成</span>
                  </div>
                </template>

                <!-- 操作确认卡片 -->
                <div v-if="msg.type === 'confirm'" class="confirm-card">
                  <div class="confirm-header">
                    <span class="confirm-icon">{{ intentIcon(msg.intent) }}</span>
                    <span class="confirm-title">{{ intentLabel(msg.intent) }}</span>
                    <span class="confirm-status">{{ msg.confirmData.status === 'pending' ? '待确认' : '已执行' }}</span>
                  </div>
                  <div class="confirm-body">
                    <div class="confirm-reason" v-if="msg.confirmData.pending_reason">{{ msg.confirmData.pending_reason }}</div>
                    <div class="confirm-field" v-if="msg.confirmData.matched_customers?.length">
                      <label>选择客户</label>
                      <el-select v-model="msg.editEntities.cust_id" placeholder="请选择目标客户" size="small" style="width:100%">
                        <el-option v-for="c in msg.confirmData.matched_customers" :key="c.id" :label="c.company || c.name" :value="c.id" />
                      </el-select>
                    </div>
                    <div class="confirm-field" v-if="msg.confirmData.matched_business?.length">
                      <label>选择商机</label>
                      <el-select v-model="msg.editEntities.business_id" placeholder="请选择目标商机" size="small" style="width:100%">
                        <el-option v-for="b in msg.confirmData.matched_business" :key="b.id" :label="b.title" :value="b.id" />
                      </el-select>
                    </div>
                    <div class="confirm-field" v-if="msg.editEntities.customer_name !== undefined && !msg.confirmData.matched_customers">
                      <label>客户/公司名</label>
                      <el-input v-model="msg.editEntities.customer_name" size="small" />
                    </div>
                    <div class="confirm-field" v-if="msg.editEntities.content !== undefined">
                      <label>跟进内容</label>
                      <el-input v-model="msg.editEntities.content" type="textarea" :rows="2" size="small" />
                    </div>
                    <div class="confirm-field" v-if="msg.editEntities.next_plan !== undefined">
                      <label>下一步计划</label>
                      <el-input v-model="msg.editEntities.next_plan" size="small" />
                    </div>
                    <div class="confirm-field" v-if="msg.editEntities.probability !== undefined">
                      <label>概率（0-100）</label>
                      <el-input-number v-model="msg.editEntities.probability" :min="0" :max="100" size="small" controls-position="right" style="width:100%" />
                    </div>
                    <div class="confirm-field" v-if="msg.editEntities.stage !== undefined">
                      <label>阶段</label>
                      <el-select v-model="msg.editEntities.stage" size="small" style="width:100%">
                        <el-option v-for="s in stages" :key="s" :label="s" :value="s" />
                      </el-select>
                    </div>
                    <div class="confirm-field" v-if="msg.editEntities.contact_name !== undefined && msg.intent === 'create_customer'">
                      <label>联系人</label>
                      <el-input v-model="msg.editEntities.contact_name" size="small" />
                    </div>
                    <div class="confirm-field" v-if="msg.editEntities.phone !== undefined && msg.intent === 'create_customer'">
                      <label>电话</label>
                      <el-input v-model="msg.editEntities.phone" size="small" />
                    </div>
                    <div class="confirm-field" v-if="msg.intent === 'batch_approve_workhours' && msg.confirmData.preview_items?.length">
                      <label>待审批工时预览（{{ msg.confirmData.pending_count }} 条，共 {{ msg.confirmData.total_hours }} 小时）</label>
                      <div class="workhour-preview">
                        <div v-for="it in msg.confirmData.preview_items" :key="it.id" class="workhour-preview-item">
                          <span class="wh-user">{{ it.user_name }}</span>
                          <span class="wh-project">{{ it.project_name }}</span>
                          <span class="wh-date">{{ it.work_date }}</span>
                          <span class="wh-hours">{{ it.hours }}h</span>
                        </div>
                        <div v-if="msg.confirmData.more_count > 0" class="workhour-preview-more">
                          … 另有 {{ msg.confirmData.more_count }} 条未展示，确认后将一并审批通过
                        </div>
                      </div>
                    </div>
                  </div>
                  <div class="confirm-actions" v-if="msg.confirmData.status === 'pending'">
                    <el-button type="primary" size="small" @click="confirmExecute(msg)" :loading="msg.executing">确认执行</el-button>
                    <el-button size="small" @click="cancelConfirm(msg)">取消</el-button>
                  </div>
                </div>
              </div>
              <div v-if="msg.role === 'user'" class="msg-avatar user-avatar">我</div>
            </div>

            <div v-if="isLoading && !streamingMsgId" class="msg-row is-assistant">
              <div class="msg-avatar">🤖</div>
              <div class="msg-body">
                <div class="typing-indicator">
                  <span class="typing-dot"></span><span class="typing-dot"></span><span class="typing-dot"></span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 输入区（ChatGPT 风格悬浮圆角） -->
        <div class="composer-wrap">
          <div class="composer">
            <el-input
              v-model="inputText"
              :placeholder="mode === 'qa' ? '给智能助手下达指令，或提问…' : '描述您的跟进/拜访/商机进展…'"
              class="composer-input"
              type="textarea"
              :autosize="{ minRows: 1, maxRows: 6 }"
              resize="none"
              :disabled="isLoading"
              @keydown.enter.exact.prevent="sendMessage"
            />
            <div class="composer-bar">
              <span class="composer-hint">Enter 发送 · Shift + Enter 换行</span>
              <div class="composer-right">
                <span v-if="speechSupported" :class="['icon-btn', { recording: isRecording }]" @click="toggleVoice">
                  {{ isRecording ? '⏹' : '🎤' }}
                </span>
                <button v-if="isLoading && mode === 'qa'" class="send-circle stop" title="停止生成" @click="stopGenerating">■</button>
                <button v-else class="send-circle" title="发送" :disabled="isLoading || !inputText.trim()" @click="sendMessage">➤</button>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- 智能决策视图 -->
      <div v-else class="decision-container">
        <el-tabs v-model="decisionTab" type="border-card" class="decision-tabs">
          <!-- 负责人推荐 -->
          <el-tab-pane label="👥 负责人推荐" name="owner">
            <div class="decision-form">
              <el-form :model="ownerForm" label-width="110px" size="small">
                <el-row :gutter="16">
                  <el-col :span="12">
                    <el-form-item label="商机标题">
                      <el-input v-model="ownerForm.business_title" placeholder="商机名称或项目标题" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="12">
                    <el-form-item label="所属行业">
                      <el-select v-model="ownerForm.industry" placeholder="选择行业" clearable style="width:100%">
                        <el-option label="软件" value="软件" />
                        <el-option label="硬件" value="硬件" />
                        <el-option label="系统集成" value="系统集成" />
                        <el-option label="服务" value="服务" />
                        <el-option label="金融" value="金融" />
                        <el-option label="政府" value="政府" />
                      </el-select>
                    </el-form-item>
                  </el-col>
                </el-row>
                <el-row :gutter="16">
                  <el-col :span="12">
                    <el-form-item label="商机金额(元)">
                      <el-input v-model="ownerForm.amount" type="number" placeholder="预估金额" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="12">
                    <el-form-item label="特殊要求">
                      <el-input v-model="ownerForm.requirements" placeholder="资质、经验等要求" />
                    </el-form-item>
                  </el-col>
                </el-row>
                <el-form-item>
                  <el-button type="primary" @click="handleRecommend" :loading="recommending">🎯 智能推荐</el-button>
                  <el-button @click="resetOwnerForm">重置</el-button>
                </el-form-item>
              </el-form>
            </div>

            <div v-if="ownerResults.length" class="decision-result">
              <h4 class="result-title">🏆 推荐结果</h4>
              <div class="recommend-list">
                <div v-for="item in ownerResults" :key="item.username" class="recommend-card">
                  <div class="rank-badge" :class="'rank-' + item.rank">{{ item.rank }}</div>
                  <div class="recommend-info">
                    <div class="recommend-header">
                      <span class="recommend-name">{{ item.name }}</span>
                      <el-tag size="small" type="info">{{ item.role }}</el-tag>
                      <span class="score">{{ item.score }}分</span>
                    </div>
                    <div class="recommend-stats">
                      <span>📋 {{ item.total_business }}</span>
                      <span>✅ {{ item.success_rate }}%</span>
                      <span>💰 {{ item.total_amount }}元</span>
                    </div>
                    <div class="recommend-reasons" v-if="item.reasons?.length">
                      <span v-for="(r, i) in item.reasons" :key="i" class="reason-tag">{{ r }}</span>
                    </div>
                  </div>
                </div>
              </div>
              <div v-if="ownerLLM" class="llm-analysis">
                <strong>🤖 AI分析：</strong>{{ ownerLLM.final_recommendation || ownerLLM.strategy_notes }}
              </div>
            </div>
          </el-tab-pane>

          <!-- 跟踪策略 -->
          <el-tab-pane label="📋 跟踪策略" name="strategy">
            <div class="decision-form">
              <el-form :model="strategyForm" label-width="110px" size="small">
                <el-form-item label="商机ID">
                  <el-input v-model="strategyForm.business_id" type="number" placeholder="输入商机ID" style="width:200px" />
                </el-form-item>
                <el-form-item label="附加上下文">
                  <el-input v-model="strategyForm.additional_context" type="textarea" :rows="2" placeholder="最新跟进情况" />
                </el-form-item>
                <el-form-item>
                  <el-button type="primary" @click="handleStrategy" :loading="strategizing">💡 生成策略</el-button>
                </el-form-item>
              </el-form>
            </div>

            <div v-if="strategyResult" class="decision-result">
              <div class="strategy-summary">
                <div class="summary-item"><span class="label">阶段：</span>{{ strategyResult.current_stage || '-' }}</div>
                <div class="summary-item"><span class="label">概率：</span>{{ strategyResult.current_probability || 0 }}%</div>
              </div>
              <div v-if="strategyResult.base_strategy" class="strategy-base">
                <div class="base-item"><span class="label">重点：</span>{{ strategyResult.base_strategy.focus }}</div>
                <div class="base-item"><span class="label">频率：</span>{{ strategyResult.base_strategy.frequency }}</div>
                <div class="base-item"><span class="label">方式：</span>{{ strategyResult.base_strategy.method }}</div>
              </div>
              <div v-if="strategyResult.action_items?.length" class="action-list">
                <h4>📌 行动计划</h4>
                <div v-for="(a, i) in strategyResult.action_items" :key="i" class="action-item">
                  <span :class="['priority', 'p-' + a.priority]">{{ a.priority }}</span>
                  <span class="action-text">{{ a.action }}</span>
                  <span class="deadline">⏰ {{ a.deadline }}</span>
                </div>
              </div>
              <div v-if="strategyResult.llm_enhancement" class="llm-analysis">
                <strong>🤖 AI建议：</strong>{{ strategyResult.llm_enhancement.enhanced_strategy }}
              </div>
            </div>
          </el-tab-pane>

          <!-- 投标评估 -->
          <el-tab-pane label="📊 投标评估" name="bid">
            <div class="decision-form">
              <el-form :model="bidForm" label-width="110px" size="small">
                <el-row :gutter="16">
                  <el-col :span="12">
                    <el-form-item label="项目名称">
                      <el-input v-model="bidForm.project_name" placeholder="招标项目名称" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="12">
                    <el-form-item label="项目类别">
                      <el-select v-model="bidForm.category" placeholder="选择类别" clearable style="width:100%">
                        <el-option label="软件" value="软件" />
                        <el-option label="硬件" value="硬件" />
                        <el-option label="系统集成" value="系统集成" />
                        <el-option label="服务" value="服务" />
                      </el-select>
                    </el-form-item>
                  </el-col>
                </el-row>
                <el-form-item label="招标要求">
                  <el-input v-model="bidForm.requirements" type="textarea" :rows="2" placeholder="关键技术要求、资质要求" />
                </el-form-item>
                <el-form-item label="投标内容">
                  <el-input v-model="bidForm.bid_content" type="textarea" :rows="3" placeholder="投标文件核心内容摘要" />
                </el-form-item>
                <el-form-item>
                  <el-button type="primary" @click="handleBidEval" :loading="evaluating">📊 开始评估</el-button>
                  <el-button @click="resetBidForm">重置</el-button>
                </el-form-item>
              </el-form>
            </div>

            <div v-if="bidResult" class="decision-result">
              <div class="score-summary">
                <div class="score-ring" :class="'level-' + bidResult.level">
                  <div class="score-value">{{ bidResult.total_score }}</div>
                  <div class="score-label">{{ bidResult.level }}</div>
                </div>
                <div class="score-info">
                  <div class="recommendation">{{ bidResult.recommendation }}</div>
                  <div class="dimensions">
                    <span v-for="(d, name) in bidResult.dimensions" :key="name" :class="['dim-tag', d.score >= 75 ? 'good' : d.score >= 60 ? 'mid' : 'low']">
                      {{ name }}: {{ d.score }}
                    </span>
                  </div>
                </div>
              </div>
              <div v-if="bidResult.improvement_suggestions?.length" class="suggestions">
                <h4>📝 改进建议</h4>
                <div v-for="(s, i) in bidResult.improvement_suggestions.slice(0, 5)" :key="i" class="suggestion-item">{{ s }}</div>
              </div>
              <div v-if="bidResult.llm_review" class="llm-analysis">
                <strong>🤖 专家评审：</strong>{{ bidResult.llm_review.expert_opinion }}
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>
      </div>
    </main>
  </div>
</template>

<script setup>
import { ref, reactive, nextTick, onMounted, computed } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'
import { renderMarkdown } from '../utils/markdown'

// ========== 基础状态 ==========
const STORAGE_KEY = 'crm_qa_conversations_v2'
const chatModes = [
  { key: 'qa', label: '智能问答', icon: '💬' },
  { key: 'agent', label: '对话录入', icon: '✍️' }
]
const conversations = ref([])
const activeConvId = ref(null)
const activeView = ref('chat')
const mode = ref('qa')
const inputText = ref('')
const isLoading = ref(false)
const chatContainer = ref(null)
const isRecording = ref(false)
const speechSupported = ref(false)
const streamingMsgId = ref(null)
let recognition = null
let abortController = null

const stages = ['引导需求', '能力展示', '方案确定', '商务谈判', '合同签订', '销售实现']

const activeConv = computed(() => conversations.value.find(c => c.id === activeConvId.value) || null)
const messages = computed(() => activeConv.value ? activeConv.value.messages : [])
const modeLabel = computed(() => (chatModes.find(m => m.key === mode.value) || {}).label || '智能问答')

// ========== 智能决策状态 ==========
const decisionTab = ref('owner')
const recommending = ref(false)
const strategizing = ref(false)
const evaluating = ref(false)
const ownerForm = reactive({ business_title: '', industry: '', amount: '', requirements: '' })
const ownerResults = ref([])
const ownerLLM = ref(null)
const strategyForm = reactive({ business_id: '', additional_context: '' })
const strategyResult = ref(null)
const bidForm = reactive({ project_name: '', bid_content: '', requirements: '', category: '' })
const bidResult = ref(null)

// ========== 快捷问题 ==========
const qaQuickQuestions = [
  '本月回款多少？',
  '待审批工时有积压吗？',
  '本月有哪些合同即将到期？',
  '待回款金额最高的客户是谁？'
]
const agentQuickQuestions = [
  '批量审批工时',
  '今天拜访了江阴科技，客户对方案满意',
  '新增客户：航天信息科技，联系人张总',
  '银河航天商机概率提升到80%'
]
const quickQuestions = computed(() => mode.value === 'qa' ? qaQuickQuestions : agentQuickQuestions)

// ========== 会话列表（按更新时间分组） ==========
const modeConversations = computed(() =>
  conversations.value.filter(c => c.mode === mode.value).sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))
)
const convGroups = computed(() => {
  const d = new Date()
  const startToday = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const startYesterday = startToday - 86400000
  const start7 = startToday - 6 * 86400000
  const buckets = { '今天': [], '昨天': [], '近 7 天': [], '更早': [] }
  for (const c of modeConversations.value) {
    const t = c.updatedAt || 0
    if (t >= startToday) buckets['今天'].push(c)
    else if (t >= startYesterday) buckets['昨天'].push(c)
    else if (t >= start7) buckets['近 7 天'].push(c)
    else buckets['更早'].push(c)
  }
  return Object.entries(buckets).filter(([, list]) => list.length)
})

// ========== 工具函数 ==========
const intentLabel = (intent) => ({ create_follow_log: '创建跟进', create_customer: '新增客户', update_business: '更新商机', batch_approve_workhours: '批量审批工时' }[intent] || '操作')
const intentIcon = (intent) => ({ create_follow_log: '📝', create_customer: '👥', update_business: '🎯', batch_approve_workhours: '⏱️' }[intent] || '⚡')
const formatTime = () => {
  const n = new Date()
  return `${n.getHours().toString().padStart(2, '0')}:${n.getMinutes().toString().padStart(2, '0')}`
}
const scrollToBottom = () => {
  nextTick(() => { if (chatContainer.value) chatContainer.value.scrollTop = chatContainer.value.scrollHeight })
}
const pushMsg = (m) => { if (activeConv.value) activeConv.value.messages.push(m) }

// ========== 会话管理 ==========
const createConv = () => {
  const conv = {
    id: Date.now() + Math.floor(Math.random() * 1000),
    title: '新对话',
    mode: mode.value,
    messages: [],
    updatedAt: Date.now()
  }
  conversations.value.unshift(conv)
  activeConvId.value = conv.id
  activeView.value = 'chat'
  return conv
}

const newChat = () => {
  if (isLoading.value) stopGenerating()
  createConv()
  persist()
  nextTick(() => { if (chatContainer.value) chatContainer.value.scrollTop = 0 })
}

const activateConv = (id) => {
  if (id === activeConvId.value && activeView.value === 'chat') return
  activeConvId.value = id
  const conv = conversations.value.find(c => c.id === id)
  if (conv) mode.value = conv.mode
  activeView.value = 'chat'
  scrollToBottom()
}

const switchMode = (m) => {
  if (isLoading.value) { ElMessage.warning('请等待当前回答完成'); return }
  mode.value = m
  activeView.value = 'chat'
  const list = conversations.value.filter(c => c.mode === m).sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))
  if (list.length) activeConvId.value = list[0].id
  else createConv()
  scrollToBottom()
}

const openDecision = () => { activeView.value = 'decision' }

const renameConv = async (conv) => {
  try {
    const { value } = await ElMessageBox.prompt('请输入新的对话名称', '重命名对话', {
      inputValue: conv.title || '',
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      inputValidator: (v) => (v && v.trim() ? true : '名称不能为空')
    })
    conv.title = value.trim().slice(0, 40)
    persist()
  } catch (e) { /* cancelled */ }
}

const deleteConv = async (conv) => {
  try {
    await ElMessageBox.confirm(`确定删除对话「${conv.title || '新对话'}」？`, '删除对话', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消'
    })
    conversations.value = conversations.value.filter(c => c.id !== conv.id)
    if (activeConvId.value === conv.id) {
      const list = conversations.value.filter(c => c.mode === mode.value)
      if (list.length) activeConvId.value = list[0].id
      else createConv()
    }
    persist()
    ElMessage.success('已删除')
  } catch (e) { /* cancelled */ }
}

const persist = () => {
  try {
    const data = conversations.value.map(c => ({
      id: c.id, title: c.title, mode: c.mode, updatedAt: c.updatedAt,
      messages: c.messages.filter(m => m.type === 'text')
        .map(m => ({ id: m.id, role: m.role, content: m.content, time: m.time }))
    }))
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data.slice(0, 60)))
  } catch (e) { /* ignore */ }
}

const restore = () => {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    const list = raw ? JSON.parse(raw) : null
    if (Array.isArray(list) && list.length) {
      conversations.value = list.map(c => ({
        id: c.id,
        title: c.title || '新对话',
        mode: c.mode || 'qa',
        updatedAt: c.updatedAt || Date.now(),
        messages: (c.messages || []).map(m => ({ ...m, type: 'text', streaming: false, thinking: [], thinkingOpen: false }))
      }))
      const latest = conversations.value.slice().sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0]
      activeConvId.value = latest.id
      mode.value = latest.mode
      return
    }
  } catch (e) { /* ignore */ }
  createConv()
}

// ========== 语音输入 ==========
const initSpeech = () => {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition
  if (!SR) { speechSupported.value = false; return }
  speechSupported.value = true
  recognition = new SR()
  recognition.lang = 'zh-CN'
  recognition.continuous = false
  recognition.interimResults = false
  recognition.onresult = (e) => { inputText.value = (inputText.value ? inputText.value + ' ' : '') + e.results[0][0].transcript }
  recognition.onerror = () => { isRecording.value = false }
  recognition.onend = () => { isRecording.value = false }
}
const toggleVoice = () => {
  if (!recognition) return
  if (isRecording.value) { recognition.stop(); isRecording.value = false }
  else { try { recognition.start(); isRecording.value = true } catch (e) { ElMessage.error('启动录音失败') } }
}

// ========== 发送消息 ==========
const sendMessage = async () => {
  const text = inputText.value.trim()
  if (!text || isLoading.value || !activeConv.value) return
  inputText.value = ''
  pushMsg({ id: Date.now(), role: 'user', type: 'text', content: text, time: formatTime() })
  if (!activeConv.value.title || activeConv.value.title === '新对话') {
    activeConv.value.title = text.slice(0, 24)
  }
  isLoading.value = true
  scrollToBottom()
  if (activeConv.value.mode === 'qa') await sendQA(text)
  else await sendAgent(text)
  isLoading.value = false
  streamingMsgId.value = null
  if (activeConv.value) activeConv.value.updatedAt = Date.now()
  persist()
  scrollToBottom()
}

/** 构造多轮对话上下文：最近 6 轮（12 条）已完成的消息，排除本轮提问 */
const buildHistory = () => {
  const list = messages.value.filter(m => m.type === 'text' && m.content && !m.streaming)
  const sliced = list[list.length - 1]?.role === 'user' ? list.slice(0, -1) : list
  return sliced.slice(-12).map(m => ({ role: m.role, content: m.content }))
}

const sendQA = async (text) => {
  const assistantMsgId = Date.now() + 1
  pushMsg({
    id: assistantMsgId,
    role: 'assistant',
    type: 'text',
    content: '',
    time: formatTime(),
    thinking: [],
    thinkingOpen: true,
    streaming: true
  })
  streamingMsgId.value = assistantMsgId
  const token = localStorage.getItem('crm_token')
  abortController = new AbortController()

  const patch = (fn) => {
    const idx = messages.value.findIndex(m => m.id === assistantMsgId)
    if (idx !== -1) fn(messages.value[idx])
  }

  try {
    const resp = await fetch('/api/ai/agent/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
      body: JSON.stringify({ text, history: buildHistory() }),
      signal: abortController.signal
    })

    if (!resp.ok) throw new Error('网络错误')
    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buffer = '', received = false
    let fullContent = ''
    while (true) {
      const { done, value } = await reader.read()
      buffer += done ? decoder.decode() + '\n' : decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop()
      for (const line of lines) {
        if (!line.startsWith('data:')) continue
        const payload = line.slice(5).trim()
        if (payload === '[DONE]') continue
        try {
          const data = JSON.parse(payload)
          if (!data.answer) continue
          if (data.type === 'status' || data.type === 'reasoning') {
            patch(m => {
              if (!m.thinking) m.thinking = []
              if (data.type === 'reasoning') {
                const last = m.thinking.length - 1
                if (last >= 0 && m.thinking[last].__reasoning) m.thinking[last].text += data.answer
                else m.thinking.push({ __reasoning: true, text: data.answer })
              } else {
                m.thinking.push({ text: data.answer })
              }
            })
          } else {
            fullContent += data.answer
            received = Boolean(fullContent.trim())
            patch(m => { m.content = fullContent })
          }
          scrollToBottom()
        } catch (e) {
          console.warn('问答流消息解析失败', e.name)
        }
      }
      if (done) break
    }
    patch(m => { if (!received) m.content = '抱歉，查询失败，请稍后重试。' })
  } catch (e) {
    if (e.name === 'AbortError') {
      patch(m => { if (!m.content) m.content = '已停止生成。' })
    } else {
      patch(m => { m.content = (m.content ? m.content + '\n\n' : '') + '网络连接异常，请稍后再试。' })
    }
  } finally {
    patch(m => { m.streaming = false; m.thinkingOpen = false })
    streamingMsgId.value = null
    abortController = null
  }
}

const stopGenerating = () => {
  if (abortController) abortController.abort()
}

/** 复制回答（Markdown 原文） */
const copyMessage = async (msg) => {
  try {
    await navigator.clipboard.writeText(msg.content || '')
    ElMessage.success('已复制到剪贴板')
  } catch (e) {
    ElMessage.warning('复制失败，请手动选择文本复制')
  }
}

/** 重新生成：删除该轮问答后重发同一个问题 */
const regenerate = async (msg) => {
  if (isLoading.value) return
  const idx = messages.value.findIndex(m => m.id === msg.id)
  if (idx === -1) return
  let uIdx = -1
  for (let i = idx - 1; i >= 0; i--) {
    if (messages.value[i].role === 'user') { uIdx = i; break }
  }
  if (uIdx === -1) return
  const userText = messages.value[uIdx].content
  messages.value.splice(uIdx, 2)
  await sendMessageWithText(userText)
}

/** 指定文本发送（重新生成用，不依赖输入框） */
const sendMessageWithText = async (text) => {
  pushMsg({ id: Date.now(), role: 'user', type: 'text', content: text, time: formatTime() })
  isLoading.value = true
  scrollToBottom()
  await sendQA(text)
  isLoading.value = false
  streamingMsgId.value = null
  if (activeConv.value) activeConv.value.updatedAt = Date.now()
  persist()
  scrollToBottom()
}

const sendAgent = async (text) => {
  try {
    const resp = await api.post('/ai/agent', { text, confirm: false }, { timeout: 30000 })
    if (resp.code !== 200) {
      pushMsg({ id: Date.now() + 2, role: 'assistant', type: 'text', content: `操作失败：${resp.message}`, time: formatTime() })
      return
    }
    const d = resp.data
    if (d.status === 'executed') {
      pushMsg({ id: Date.now() + 2, role: 'assistant', type: 'text', content: d.reply || '操作已完成。', time: formatTime() })
    } else if (d.status === 'pending') {
      const editEntities = { ...d.entities }
      if (d.data?.matched_customers) editEntities.cust_id = null
      if (d.data?.matched_business) editEntities.business_id = null
      pushMsg({
        id: Date.now() + 2, role: 'assistant', type: 'confirm',
        content: d.reply || '请确认：', time: formatTime(), intent: d.intent,
        confirmData: { status: 'pending', ...d.data }, editEntities, executing: false
      })
    } else {
      pushMsg({ id: Date.now() + 2, role: 'assistant', type: 'text', content: d.reply || '未能识别意图。', time: formatTime() })
    }
  } catch (e) {
    pushMsg({ id: Date.now() + 2, role: 'assistant', type: 'text', content: '请求异常。', time: formatTime() })
  }
}

const confirmExecute = async (msg) => {
  msg.executing = true
  try {
    const resp = await api.post('/ai/agent', { text: msg.editEntities.content || msg.content, confirm: true, intent: msg.intent, entities: msg.editEntities }, { timeout: 30000 })
    if (resp.code === 200 && resp.data.status === 'executed') {
      msg.confirmData.status = 'executed'
      pushMsg({ id: Date.now() + 3, role: 'assistant', type: 'text', content: resp.data.reply || '执行成功！', time: formatTime() })
    } else ElMessage.error(resp.message || '执行失败')
  } catch (e) { ElMessage.error('执行请求异常') }
  finally { msg.executing = false; scrollToBottom() }
}

const cancelConfirm = (msg) => {
  msg.confirmData.status = 'cancelled'
  pushMsg({ id: Date.now() + 4, role: 'assistant', type: 'text', content: '已取消。', time: formatTime() })
  scrollToBottom()
}

const askQuickQuestion = (question) => { inputText.value = question; sendMessage() }

// ========== 智能决策功能 ==========
async function handleRecommend() {
  if (!ownerForm.business_title) { ElMessage.warning('请输入商机标题'); return }
  recommending.value = true
  try {
    const res = await api.post('/agent/recommend-owner', {
      business_title: ownerForm.business_title,
      industry: ownerForm.industry,
      amount: ownerForm.amount ? Number(ownerForm.amount) : 0,
      requirements: ownerForm.requirements
    })
    if (res.code === 200) { ownerResults.value = res.data.recommendations; ownerLLM.value = res.data.llm_analysis; ElMessage.success('推荐完成') }
    else ElMessage.error(res.message)
  } catch (e) { ElMessage.error('推荐失败') }
  finally { recommending.value = false }
}

function resetOwnerForm() {
  Object.assign(ownerForm, { business_title: '', industry: '', amount: '', requirements: '' })
  ownerResults.value = []; ownerLLM.value = null
}

async function handleStrategy() {
  if (!strategyForm.business_id) { ElMessage.warning('请输入商机ID'); return }
  strategizing.value = true
  try {
    const res = await api.post('/agent/tracking-strategy', {
      business_id: Number(strategyForm.business_id),
      additional_context: strategyForm.additional_context
    })
    if (res.code === 200) { strategyResult.value = res.data; ElMessage.success('策略生成完成') }
    else ElMessage.error(res.message)
  } catch (e) { ElMessage.error('生成失败') }
  finally { strategizing.value = false }
}

async function handleBidEval() {
  if (!bidForm.project_name) { ElMessage.warning('请输入项目名称'); return }
  evaluating.value = true
  try {
    const res = await api.post('/agent/bid-evaluation', {
      project_name: bidForm.project_name,
      bid_content: bidForm.bid_content,
      requirements: bidForm.requirements,
      category: bidForm.category
    })
    if (res.code === 200) { bidResult.value = res.data; ElMessage.success('评估完成') }
    else ElMessage.error(res.message)
  } catch (e) { ElMessage.error('评估失败') }
  finally { evaluating.value = false }
}

function resetBidForm() {
  Object.assign(bidForm, { project_name: '', bid_content: '', requirements: '', category: '' })
  bidResult.value = null
}

onMounted(() => { initSpeech(); restore(); scrollToBottom() })
</script>

<style scoped>
/* ========== 整体布局 ========== */
.qa-page {
  display: flex;
  height: calc(100vh - 180px);
  min-height: 520px;
  background: #fff;
  border: 1px solid #e8e8e8;
  border-radius: 14px;
  overflow: hidden;
}

/* ========== 左侧会话栏 ========== */
.sidebar {
  width: 262px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: #f7f7f8;
  border-right: 1px solid #ececec;
}

.sidebar-head { padding: 12px; }

.new-chat-btn {
  width: 100%;
  height: 38px;
  border: 1px solid #e0e0e0;
  background: #fff;
  border-radius: 10px;
  font-size: 13px;
  color: #333;
  cursor: pointer;
  transition: all 0.15s;
}
.new-chat-btn:hover { background: #f0f0f1; }
.new-chat-btn:disabled { opacity: 0.55; cursor: not-allowed; }
.new-chat-btn .plus { margin-right: 4px; font-weight: 600; }

.mode-switch {
  display: flex;
  gap: 6px;
  padding: 0 12px 8px;
}
.mode-item {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 6px 0;
  font-size: 12px;
  color: #555;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.15s;
}
.mode-item:hover { background: #ececec; }
.mode-item.active { background: #fff; color: #111; font-weight: 500; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }

.conv-list {
  flex: 1;
  overflow-y: auto;
  padding: 4px 8px 12px;
}
.conv-group-title {
  font-size: 11px;
  color: #9a9a9f;
  padding: 10px 8px 4px;
  font-weight: 500;
}
.conv-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  cursor: pointer;
  font-size: 13px;
  color: #333;
  transition: background 0.15s;
}
.conv-item:hover { background: #ececec; }
.conv-item.active { background: #e8e8ea; font-weight: 500; }
.conv-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conv-actions { display: none; gap: 2px; }
.conv-item:hover .conv-actions { display: flex; }
.conv-act {
  width: 20px; height: 20px;
  display: flex; align-items: center; justify-content: center;
  border-radius: 5px;
  font-size: 12px;
  color: #777;
}
.conv-act:hover { background: #dcdcdf; color: #111; }
.conv-empty { font-size: 12px; color: #a0a0a5; text-align: center; padding: 24px 0; }

.sidebar-foot {
  border-top: 1px solid #ececec;
  padding: 10px 12px 12px;
}
.foot-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 13px;
  color: #333;
  cursor: pointer;
}
.foot-item:hover { background: #ececec; }
.foot-item.active { background: #e8e8ea; font-weight: 500; }
.foot-tip { font-size: 11px; color: #a8a8ad; padding: 8px 10px 0; }

/* ========== 右侧主区 ========== */
.main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: #fff;
}

.main-head {
  height: 48px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 20px;
  border-bottom: 1px solid #f0f0f0;
}
.main-title {
  font-size: 14px;
  font-weight: 600;
  color: #222;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.main-badge {
  font-size: 11px;
  color: #666;
  background: #f2f2f3;
  padding: 2px 8px;
  border-radius: 10px;
}

.chat-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 20px 0 8px;
}

/* ========== 欢迎页 ========== */
.welcome {
  max-width: 760px;
  margin: 8vh auto 0;
  padding: 0 24px;
  text-align: center;
}
.welcome-logo {
  width: 56px; height: 56px;
  margin: 0 auto 16px;
  border-radius: 16px;
  background: linear-gradient(135deg, #6f7cf5, #a855f7);
  display: flex; align-items: center; justify-content: center;
  font-size: 28px;
  box-shadow: 0 8px 20px rgba(111, 124, 245, 0.25);
}
.welcome h1 { font-size: 26px; color: #1f1f1f; margin: 0 0 8px; font-weight: 600; }
.welcome-sub { font-size: 13px; color: #8a8a8f; margin: 0 0 28px; line-height: 1.6; }
.suggest-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.suggest-card {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 12px 14px;
  border: 1px solid #e8e8e8;
  border-radius: 12px;
  text-align: left;
  font-size: 13px;
  color: #333;
  cursor: pointer;
  transition: all 0.15s;
  background: #fff;
}
.suggest-card:hover { background: #fafafa; border-color: #d6d6d9; }
.suggest-icon { flex-shrink: 0; }
.suggest-text { line-height: 1.5; }

/* ========== 消息流 ========== */
.msg-list {
  max-width: 780px;
  margin: 0 auto;
  padding: 0 20px;
  display: flex;
  flex-direction: column;
  gap: 22px;
}
.msg-row {
  display: flex;
  gap: 10px;
  animation: fadeIn 0.25s ease;
}
@keyframes fadeIn { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: translateY(0); } }

.msg-row.is-user { justify-content: flex-end; }
.msg-avatar {
  width: 30px; height: 30px;
  border-radius: 50%;
  flex-shrink: 0;
  display: flex; align-items: center; justify-content: center;
  font-size: 16px;
  background: #f2f2f3;
}
.msg-avatar.user-avatar {
  background: #1f6feb;
  color: #fff;
  font-size: 12px;
  font-weight: 600;
}
.msg-body { max-width: 100%; min-width: 0; }
.msg-row.is-user .msg-body {
  max-width: 72%;
  background: #f4f4f5;
  border-radius: 18px;
  padding: 10px 16px;
}
.msg-row.is-assistant .msg-body {
  flex: 1;
  padding-top: 4px;
}

.msg-text { font-size: 14px; line-height: 1.75; color: #1f1f1f; word-break: break-word; white-space: pre-wrap; }
.msg-row.is-user .msg-text { white-space: pre-wrap; }

/* 深度思考折叠面板 */
.thinking-panel {
  background: #f8f9fc;
  border: 1px solid #e4e7ed;
  border-left: 3px solid #a78bfa;
  border-radius: 8px;
  margin-bottom: 10px;
  font-size: 12px;
  color: #606266;
}
.thinking-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  cursor: pointer;
  user-select: none;
}
.thinking-title { display: flex; align-items: center; gap: 6px; font-weight: 600; color: #7c3aed; }
.thinking-dot { width: 7px; height: 7px; border-radius: 50%; background: #c0c4cc; display: inline-block; }
.thinking-dot.active { background: #7c3aed; animation: pulse 1.2s infinite; }
@keyframes pulse { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.45; transform: scale(0.8); } }
.thinking-toggle { color: #909399; font-size: 11px; }
.thinking-body {
  padding: 0 12px 10px 12px;
  border-top: 1px dashed #e4e7ed;
  max-height: 220px;
  overflow-y: auto;
}
.thinking-line { padding: 4px 0; line-height: 1.6; white-space: pre-wrap; word-break: break-word; }

/* 流式光标 */
.stream-cursor {
  display: inline-block;
  width: 7px; height: 15px;
  background: #6f7cf5;
  margin-left: 2px;
  vertical-align: text-bottom;
  animation: blink 1s step-end infinite;
}
@keyframes blink { 0%, 49% { opacity: 1; } 50%, 100% { opacity: 0; } }

/* 消息操作 */
.msg-actions { display: flex; align-items: center; gap: 12px; margin-top: 6px; }
.msg-action { font-size: 12px; color: #8a8a8f; cursor: pointer; transition: color 0.15s; }
.msg-action:hover { color: #1f6feb; }
.msg-action.disabled { color: #c9c9cd; cursor: not-allowed; }

/* Markdown */
.md-body { white-space: normal !important; }
.md-body :deep(.md-h2), .md-body :deep(.md-h3), .md-body :deep(.md-h4) {
  margin: 12px 0 6px; font-weight: 600; color: #1f1f1f; line-height: 1.4;
}
.md-body :deep(.md-h2) { font-size: 17px; }
.md-body :deep(.md-h3) { font-size: 15px; }
.md-body :deep(.md-h4) { font-size: 14px; }
.md-body :deep(.md-p) { margin: 6px 0; line-height: 1.75; }
.md-body :deep(.md-ul), .md-body :deep(.md-ol) { margin: 6px 0; padding-left: 20px; }
.md-body :deep(.md-ul li), .md-body :deep(.md-ol li) { margin: 3px 0; line-height: 1.7; }
.md-body :deep(.md-code) {
  background: #f2f2f3; padding: 1px 5px; border-radius: 4px;
  font-family: Consolas, Monaco, monospace; font-size: 12px; color: #c7254e;
}
.md-body :deep(.md-pre) {
  background: #1e1e2e; color: #e2e8f0; padding: 10px 12px;
  border-radius: 8px; overflow-x: auto; margin: 8px 0;
}
.md-body :deep(.md-pre code) { font-family: Consolas, Monaco, monospace; font-size: 12px; }
.md-body :deep(.md-table) { border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 13px; }
.md-body :deep(.md-table th), .md-body :deep(.md-table td) { border: 1px solid #e2e8f0; padding: 6px 10px; text-align: left; }
.md-body :deep(.md-table th) { background: #f7fafc; font-weight: 600; }
.md-body :deep(.md-hr) { border: none; border-top: 1px solid #e2e8f0; margin: 10px 0; }
.md-body :deep(a) { color: #1f6feb; text-decoration: underline; }

.typing-indicator { display: flex; gap: 4px; padding: 10px 4px; }
.typing-dot { width: 7px; height: 7px; background: #a0aec0; border-radius: 50%; animation: typing 1.4s infinite; }
.typing-dot:nth-child(2) { animation-delay: 0.2s; }
.typing-dot:nth-child(3) { animation-delay: 0.4s; }
@keyframes typing { 0%, 60%, 100% { transform: translateY(0); } 30% { transform: translateY(-5px); } }

/* ========== 输入区 ========== */
.composer-wrap {
  flex-shrink: 0;
  padding: 10px 20px 14px;
  background: linear-gradient(to bottom, rgba(255,255,255,0), #fff 40%);
}
.composer {
  max-width: 780px;
  margin: 0 auto;
  border: 1px solid #dcdcdc;
  border-radius: 22px;
  padding: 10px 12px 8px;
  background: #fff;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.05);
  transition: border-color 0.15s;
}
.composer:focus-within { border-color: #b9b9bd; }
.composer-input :deep(.el-textarea__inner) {
  border: none;
  box-shadow: none;
  padding: 2px 4px;
  font-size: 14px;
  line-height: 1.6;
  background: transparent;
}
.composer-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 4px;
}
.composer-hint { font-size: 11px; color: #b0b0b5; }
.composer-right { display: flex; align-items: center; gap: 8px; }
.icon-btn {
  width: 30px; height: 30px;
  border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  font-size: 15px;
  cursor: pointer;
  color: #666;
  transition: background 0.15s;
}
.icon-btn:hover { background: #f2f2f3; }
.icon-btn.recording { background: #fc8181; color: #fff; animation: pulse 1s infinite; }
.send-circle {
  width: 32px; height: 32px;
  border-radius: 50%;
  border: none;
  background: #1f1f1f;
  color: #fff;
  font-size: 13px;
  display: flex; align-items: center; justify-content: center;
  cursor: pointer;
  transition: opacity 0.15s;
}
.send-circle:hover { opacity: 0.85; }
.send-circle:disabled { background: #d9d9de; cursor: not-allowed; }
.send-circle.stop { background: #e53e3e; font-size: 10px; }

/* ========== 确认卡片 ========== */
.confirm-card {
  background: #fffaf0;
  border: 1px solid #fbd38d;
  border-radius: 12px;
  padding: 14px;
  margin-top: 10px;
  max-width: 620px;
}
.confirm-header { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.confirm-icon { font-size: 18px; }
.confirm-title { font-weight: 600; color: #744210; }
.confirm-status { font-size: 12px; padding: 2px 8px; border-radius: 10px; background: #faf089; color: #744210; }
.confirm-body { margin-bottom: 12px; }
.confirm-field { margin-bottom: 8px; }
.confirm-field label { display: block; font-size: 12px; color: #718096; margin-bottom: 4px; }
.confirm-reason { font-size: 13px; color: #744210; margin-bottom: 8px; }
.confirm-actions { display: flex; gap: 8px; }

.workhour-preview { max-height: 220px; overflow-y: auto; border: 1px solid #f6e05e; border-radius: 6px; background: #fffff0; }
.workhour-preview-item {
  display: flex; align-items: center; gap: 8px;
  padding: 6px 10px; font-size: 12px;
  border-bottom: 1px dashed #faf089;
}
.workhour-preview-item:last-child { border-bottom: none; }
.workhour-preview-item .wh-user { font-weight: 600; color: #2d3748; min-width: 48px; }
.workhour-preview-item .wh-project { flex: 1; color: #4a5568; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.workhour-preview-item .wh-date { color: #a0aec0; }
.workhour-preview-item .wh-hours { color: #c05621; font-weight: 600; }
.workhour-preview-more { padding: 6px 10px; font-size: 12px; color: #b7791f; }

/* ========== 智能决策 ========== */
.decision-container { flex: 1; overflow-y: auto; padding: 16px; background: #fafafa; }
.decision-tabs { border-radius: 10px; }
.decision-form { padding: 16px; background: #f7fafc; border-radius: 8px; margin-bottom: 16px; }
.decision-result { background: #fff; border-radius: 10px; padding: 16px; }
.result-title { font-size: 16px; color: #2d3748; margin: 0 0 12px 0; }

.recommend-list { display: flex; flex-direction: column; gap: 10px; }
.recommend-card {
  display: flex; gap: 12px;
  background: linear-gradient(135deg, #f8fafc 0%, #eef4f8 100%);
  border-radius: 10px; padding: 12px;
}
.rank-badge {
  width: 36px; height: 36px; border-radius: 50%;
  background: #cbd5e0;
  display: flex; align-items: center; justify-content: center;
  font-weight: 700; color: #2d3748; flex-shrink: 0;
}
.rank-1 { background: linear-gradient(135deg, #ffd700, #ffa500); color: #fff; }
.rank-2 { background: linear-gradient(135deg, #c0c0c0, #a0aec0); color: #fff; }
.rank-3 { background: linear-gradient(135deg, #cd7f32, #a0522d); color: #fff; }
.recommend-info { flex: 1; }
.recommend-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.recommend-name { font-weight: 600; color: #2d3748; }
.score { margin-left: auto; font-weight: 700; color: #4ecdc4; }
.recommend-stats { display: flex; gap: 12px; color: #718096; font-size: 12px; }
.recommend-reasons { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.reason-tag { background: #ebf8ff; color: #3182ce; padding: 2px 8px; border-radius: 10px; font-size: 11px; }

.llm-analysis { margin-top: 12px; padding: 12px; background: #faf5ff; border-radius: 8px; font-size: 13px; line-height: 1.6; }

.strategy-summary, .strategy-base { display: flex; gap: 16px; margin-bottom: 12px; flex-wrap: wrap; }
.summary-item, .base-item { background: #f7fafc; padding: 8px 12px; border-radius: 6px; }
.summary-item .label, .base-item .label { color: #718096; font-size: 12px; }

.action-list h4 { margin: 12px 0 8px 0; font-size: 14px; }
.action-item { display: flex; align-items: center; gap: 8px; padding: 6px 0; font-size: 13px; }
.priority { padding: 2px 8px; border-radius: 10px; font-size: 11px; font-weight: 600; color: #fff; }
.p-高 { background: #e53e3e; }
.p-中 { background: #dd6b20; }
.p-低 { background: #38a169; }
.action-text { flex: 1; }
.deadline { color: #ed8936; font-size: 12px; }

.score-summary { display: flex; gap: 20px; align-items: center; margin-bottom: 16px; }
.score-ring {
  width: 100px; height: 100px; border-radius: 50%;
  display: flex; flex-direction: column;
  align-items: center; justify-content: center;
  flex-shrink: 0; border: 5px solid;
}
.level-优秀 { border-color: #48bb78; background: #f0fff4; }
.level-良好 { border-color: #4299e1; background: #ebf8ff; }
.level-合格 { border-color: #ecc94b; background: #fffff0; }
.level-风险 { border-color: #f56565; background: #fff5f5; }
.score-value { font-size: 28px; font-weight: 700; color: #2d3748; }
.score-label { font-size: 12px; color: #718096; }
.recommendation { color: #4ecdc4; font-weight: 500; margin-bottom: 8px; }
.dimensions { display: flex; flex-wrap: wrap; gap: 6px; }
.dim-tag { padding: 3px 10px; border-radius: 12px; font-size: 12px; }
.dim-tag.good { background: #c6f6d5; color: #22543d; }
.dim-tag.mid { background: #fef3c7; color: #92400e; }
.dim-tag.low { background: #fed7d7; color: #742a2a; }

.suggestions { margin-top: 12px; }
.suggestions h4 { margin: 0 0 8px 0; font-size: 14px; }
.suggestion-item { padding: 6px 0; font-size: 13px; color: #4a5568; border-bottom: 1px dashed #e2e8f0; }
.suggestion-item:last-child { border-bottom: none; }

/* 窄屏适配 */
@media (max-width: 900px) {
  .sidebar { width: 210px; }
  .suggest-grid { grid-template-columns: 1fr; }
}
</style>
