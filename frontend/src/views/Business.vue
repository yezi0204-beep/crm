<template>
  <div class="business">
    <div class="header-row">
      <div class="header-left">
        <el-button type="primary" @click="addBusiness" class="add-btn">
          <el-icon><Plus /></el-icon>
          添加商机
        </el-button>
        <el-button @click="exportBusiness" class="export-btn">
          <el-icon><Download /></el-icon>
          导出商机
        </el-button>
        <el-button v-if="canEditOwner" @click="openFieldManager" class="export-btn">⚙️ 自定义字段</el-button>
        <el-select v-model="statusFilter" @change="fetchBusiness" placeholder="状态筛选" class="status-filter">
          <el-option label="全部" value="all" />
          <el-option label="进行中" value="active" />
          <el-option label="输单" value="lost" />
          <el-option label="暂缓" value="paused" />
          <el-option label="已作废" value="deleted" />
        </el-select>
      </div>
      <div class="search-wrapper">
        <el-input
          v-model="searchKeyword"
          placeholder="搜索商机名称、客户..."
          class="search-input"
          clearable
          @keyup.enter="handleSearch"
        >
          <template #prefix>
            <span>🔍</span>
          </template>
        </el-input>
        <el-button @click="handleSearch" class="search-btn">搜索</el-button>
      </div>
    </div>

    <el-collapse style="margin-bottom:12px">
      <el-collapse-item title="按来源核对签约和预测（当前筛选范围，金额单位为元）" name="channel">
        <el-table :data="channelSummary" size="small" stripe>
          <el-table-column prop="source" label="商机来源" min-width="140" />
          <el-table-column prop="count" label="商机数" />
          <el-table-column prop="contacted" label="有跟进记录" />
          <el-table-column prop="lost" label="输单" />
          <el-table-column prop="won" label="已签商机" />
          <el-table-column prop="signed" label="签约额" />
          <el-table-column prop="remaining" label="待签预算" />
          <el-table-column prop="weighted" label="加权预测" />
        </el-table>
        <small>统计关联的有效非框架合同。待签预算仅含进行中且概率低于 100% 的商机，按剩余预算乘成交概率计算预测。查看输单请选择全部或输单。</small>
      </el-collapse-item>
    </el-collapse>
    <div v-if="hasProbFilter" class="prob-filter-bar">
      <el-tag type="warning" closable @close="clearProbFilter">
        <el-icon style="vertical-align: middle; margin-right: 4px;"><Filter /></el-icon>
        概率筛选：{{ probFilterLabel }}（共 {{ filteredBusiness.length }} 条商机）
      </el-tag>
      <el-button size="small" text type="primary" @click="clearProbFilter">清除筛选</el-button>
    </div>
    
    <div class="table-container">
      <div class="table-wrapper">
        <el-table :data="filteredBusiness" stripe border class="data-table" max-height="70vh">
          <el-table-column prop="title" label="商机名称" min-width="130" sortable show-overflow-tooltip />
          <el-table-column prop="customer_name" label="客户" min-width="110" sortable show-overflow-tooltip />
          <el-table-column prop="stakeholder" label="干系人" min-width="90" sortable />
          <el-table-column prop="amount" label="预算(元)" min-width="100" sortable>
            <template #default="scope">
              {{ formatAmount(scope.row.amount) }}
            </template>
          </el-table-column>
          <el-table-column prop="customer_relation" label="客情关系" min-width="90" />
          <el-table-column prop="probability" label="项目落实概率" min-width="140" sortable>
            <template #default="scope">
              <div class="probability-cell">
                <el-tag :type="getProbabilityType(scope.row.probability)" size="small">
                  {{ getProbabilityLabel(scope.row.probability) }}
                </el-tag>
                <span class="probability-value">{{ scope.row.probability || 0 }}%</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="签约核对（元）" min-width="180">
            <template #default="{row}">
              <div>已签 {{ row.signed_amount }} · 剩余 {{ row.remaining_amount }}</div>
              <el-tag v-if="Number(row.probability) === 100 && !row.signed_amount" type="danger">已实现，待关联合同</el-tag>
              <el-tag v-else-if="row.signed_amount && row.probability < 100" type="warning">{{ row.remaining_amount ? '部分签约' : '已覆盖预算，请核对阶段' }}</el-tag>
              <el-tag v-if="row.review_date" type="warning">{{ row.review_date }} 复查</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="线索首跟" min-width="135">
            <template #default="{row}">
              <span v-if="row.first_contact">{{ String(row.first_contact).slice(0,16) }}</span>
              <el-tag v-else-if="row.contact_due" :type="Date.parse(row.contact_due) < Date.now() ? 'danger' : 'warning'">{{ Date.parse(row.contact_due) < Date.now() ? '超时' : '待跟进' }} {{ row.contact_due.slice(5,16).replace('T',' ') }}</el-tag>
              <span v-else>—</span>
            </template>
          </el-table-column>
          <el-table-column prop="predict_date" label="预计成交" min-width="120" sortable :formatter="formatPredictDate" />
          <el-table-column prop="owner_name" label="负责人" min-width="80" sortable />
          <el-table-column prop="created_at" label="创建时间" min-width="130" sortable />
          <el-table-column
            v-for="f in customFields"
            :key="f.field_key"
            :label="f.field_name"
            min-width="110"
            show-overflow-tooltip
          >
            <template #default="scope">{{ formatCustomValue(scope.row.ext_data?.[f.field_key]) }}</template>
          </el-table-column>
          <el-table-column label="操作" min-width="180" fixed="right">
            <template #default="scope">
              <template v-if="scope.row.status === 'active'">
                <el-button size="small" @click="editBusiness(scope.row)">编辑</el-button>
                <el-button size="small" type="warning" @click="showFollow(scope.row)">跟进</el-button>
                <el-button size="small" type="danger" @click="deleteBusiness(scope.row)">结束 / 暂缓</el-button>
              </template>
              <template v-else>
                <el-tooltip v-if="scope.row.reject_reason" :content="'处理原因：' + scope.row.reject_reason" placement="top">
                  <span class="reject-reason-tag">{{ scope.row.reject_reason }}</span>
                </el-tooltip>
                <el-button size="small" type="success" @click="restoreBusiness(scope.row)">恢复</el-button>
              </template>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>
    
    <el-dialog v-model="showAddModal" :title="businessForm.id ? '编辑商机' : '添加商机'" width="500px" :close-on-click-modal="false" :close-on-press-escape="false">
      <el-form :model="businessForm" :rules="rules" ref="formRef">
        <el-form-item label="商机名称" prop="title">
          <el-input v-model="businessForm.title" />
        </el-form-item>
        <el-form-item label="客户" prop="cust_id">
          <el-select v-model="businessForm.cust_id" placeholder="请选择客户" filterable remote :remote-method="searchCustomers">
            <el-option v-for="customer in customers" :key="customer.id" :label="customer.company || customer.name" :value="customer.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="干系人">
          <el-select v-model="businessForm.stakeholder" placeholder="请选择干系人" filterable allow-create>
            <el-option v-for="customer in customers" :key="customer.id" :label="customer.name" :value="customer.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="金额(元)" prop="amount">
          <el-input-number v-model="businessForm.amount" :min="0" :step="0.01" :precision="2" />
        </el-form-item>
        <el-form-item label="项目落实概率">
          <el-select v-model="businessForm.probability" @change="onProbabilityChange">
            <el-option-group label="引导需求阶段 (0-30%)">
              <el-option label="0% - 定位目标客户" :value="0" />
              <el-option label="10% - 发现潜在客户" :value="10" />
              <el-option label="20% - 意向客户" :value="20" />
              <el-option label="30% - 引导客户立项" :value="30" />
            </el-option-group>
            <el-option-group label="能力展示阶段 (30-60%)">
              <el-option label="40% - 获得初步认可" :value="40" />
              <el-option label="50% - 方案交流" :value="50" />
              <el-option label="60% - 沟通技术方案" :value="60" />
            </el-option-group>
            <el-option-group label="方案确定阶段 (60-80%)">
              <el-option label="70% - 进入候选名单" :value="70" />
              <el-option label="80% - 投标" :value="80" />
            </el-option-group>
            <el-option-group label="商务谈判阶段 (80-90%)">
              <el-option label="85% - 成为候选人" :value="85" />
              <el-option label="90% - 进行商务谈判" :value="90" />
            </el-option-group>
            <el-option-group label="合同签订阶段 (90-100%)">
              <el-option label="95% - 办理合同签订手续" :value="95" />
            </el-option-group>
            <el-option-group label="销售实现 (100%)">
              <el-option label="100% - 完成合同签订" :value="100" />
            </el-option-group>
          </el-select>
        </el-form-item>
        <el-form-item label="预计成交日期">
          <el-date-picker v-model="businessForm.predict_date" type="month" value-format="YYYY-MM" placeholder="选择年月" />
        </el-form-item>
        <el-form-item label="行业">
          <el-input v-model="businessForm.industry" />
        </el-form-item>
        <el-form-item label="地区">
          <el-input v-model="businessForm.region" />
        </el-form-item>
        <el-form-item label="负责人">
          <el-select v-model="businessForm.owner_id" :disabled="!canEditOwner" placeholder="请选择负责人">
            <el-option v-for="user in users" :key="user.username" :label="user.name" :value="user.username" />
          </el-select>
        </el-form-item>
        <el-form-item label="客情关系">
          <el-select v-model="businessForm.customer_relation">
            <el-option label="初次接触" value="初次接触" />
            <el-option label="熟悉" value="熟悉" />
            <el-option label="良好" value="良好" />
            <el-option label="紧密" value="紧密" />
            <el-option label="战略合作" value="战略合作" />
          </el-select>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="businessForm.note" type="textarea" :rows="3" placeholder="商机备注信息" />
        </el-form-item>
        <el-form-item
          v-for="f in customFields"
          :key="f.field_key"
          :label="f.field_name"
          :required="f.required"
        >
          <el-input v-if="f.field_type === 'text'" v-model="businessForm.ext_data[f.field_key]" />
          <el-input-number
            v-else-if="f.field_type === 'number'"
            v-model="businessForm.ext_data[f.field_key]"
            :controls-position="'right'"
            style="width: 100%"
          />
          <el-date-picker
            v-else-if="f.field_type === 'date'"
            v-model="businessForm.ext_data[f.field_key]"
            type="date"
            value-format="YYYY-MM-DD"
            style="width: 100%"
          />
          <el-select v-else-if="f.field_type === 'select'" v-model="businessForm.ext_data[f.field_key]" clearable>
            <el-option v-for="opt in f.options" :key="opt" :label="opt" :value="opt" />
          </el-select>
          <el-select v-else-if="f.field_type === 'multiselect'" v-model="businessForm.ext_data[f.field_key]" multiple clearable>
            <el-option v-for="opt in f.options" :key="opt" :label="opt" :value="opt" />
          </el-select>
        </el-form-item>
      </el-form>
      
      <div v-if="businessForm.id" class="plan-history-section">
        <el-divider content-position="left">历史工作计划</el-divider>
        <el-timeline v-if="planHistory.length > 0">
          <el-timeline-item 
            v-for="item in planHistory" 
            :key="item.id" 
            :timestamp="item.created_at"
            placement="top"
          >
            <el-card>
              <div class="plan-history-header">
                <span class="plan-type" :class="item.plan_type">{{ item.plan_type === 'weekly' ? '本周计划' : '下周计划' }}</span>
                <span class="plan-week">{{ item.week_label }}</span>
              </div>
              <div class="plan-content">{{ item.content }}</div>
            </el-card>
          </el-timeline-item>
        </el-timeline>
        <div v-else class="empty-history">
          暂无历史工作计划
        </div>
      </div>
      
      <template #footer>
        <el-button @click="showAddModal = false">取消</el-button>
        <el-button type="primary" @click="saveBusiness">确定</el-button>
      </template>
    </el-dialog>

    <!-- 自定义字段管理 -->
    <el-dialog v-model="showFieldManager" title="自定义字段管理（商机）" width="720px">
      <div style="margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center;">
        <span style="color: #909399; font-size: 13px;">为商机对象扩展字段，保存后表格列与表单项自动生效</span>
        <el-button type="primary" size="small" @click="startAddField">新增字段</el-button>
      </div>
      <el-table :data="fieldList" size="small" border max-height="420">
        <el-table-column prop="field_name" label="字段名称" min-width="120" />
        <el-table-column label="类型" width="90" align="center">
          <template #default="{ row }">{{ fieldTypeLabel(row.field_type) }}</template>
        </el-table-column>
        <el-table-column label="可选项" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ (row.options && row.options.length) ? row.options.join('、') : '-' }}</template>
        </el-table-column>
        <el-table-column label="必填" width="60" align="center">
          <template #default="{ row }">{{ row.required ? '是' : '否' }}</template>
        </el-table-column>
        <el-table-column prop="sort_order" label="排序" width="60" align="center" />
        <el-table-column label="状态" width="70" align="center">
          <template #default="{ row }">
            <el-tag :type="row.is_active ? 'success' : 'info'" size="small">{{ row.is_active ? '启用' : '停用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="140" fixed="right">
          <template #default="{ row }">
            <el-button size="small" @click="startEditField(row)">编辑</el-button>
            <el-button size="small" type="danger" @click="removeField(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-dialog v-model="showFieldForm" :title="fieldForm.id ? '编辑字段' : '新增字段'" width="420px" append-to-body :close-on-click-modal="false">
        <el-form :model="fieldForm" label-width="90px">
          <el-form-item label="字段名称" required>
            <el-input v-model="fieldForm.field_name" placeholder="如：招标编号" maxlength="30" />
          </el-form-item>
          <el-form-item label="字段类型">
            <el-select v-model="fieldForm.field_type" style="width: 100%">
              <el-option label="单行文本" value="text" />
              <el-option label="数字" value="number" />
              <el-option label="日期" value="date" />
              <el-option label="单选" value="select" />
              <el-option label="多选" value="multiselect" />
            </el-select>
          </el-form-item>
          <el-form-item
            v-if="fieldForm.field_type === 'select' || fieldForm.field_type === 'multiselect'"
            label="可选项" required
          >
            <el-input v-model="fieldForm.optionsText" type="textarea" :rows="3" placeholder="每行一个选项" />
          </el-form-item>
          <el-form-item label="必填">
            <el-switch v-model="fieldForm.required" />
          </el-form-item>
          <el-form-item label="排序">
            <el-input-number v-model="fieldForm.sort_order" :min="0" :max="999" />
          </el-form-item>
          <el-form-item v-if="fieldForm.id" label="状态">
            <el-switch v-model="fieldForm.is_active" active-text="启用" inactive-text="停用" />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="showFieldForm = false">取消</el-button>
          <el-button type="primary" @click="saveField">确定</el-button>
        </template>
      </el-dialog>
    </el-dialog>

    <el-dialog v-model="showFollowModal" :title="`商机跟进 - ${currentBusiness?.title}`" width="700px" :close-on-click-modal="false" :close-on-press-escape="false">
      <div class="follow-container">
        <div class="follow-history">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px;">
            <h4>跟进记录</h4>
            <el-input 
              v-model="followSearchKeyword" 
              placeholder="搜索记录内容、主题、参与人..." 
              size="small" 
              style="width: 250px;"
              clearable
              @input="handleFollowSearch"
            />
          </div>
          <el-timeline v-if="followLogs.length > 0">
            <el-timeline-item 
              v-for="log in followLogs" 
              :key="log.id" 
              :timestamp="log.created_at"
              placement="top"
            >
              <el-card>
                <div class="log-header">
                  <span class="log-user">{{ log.user_name || log.user_id }}</span>
                  <span class="log-time">{{ log.log_time || log.created_at }}</span>
                </div>
                <div class="log-subject" v-if="log.subject">{{ log.subject }}</div>
                <div class="log-content">{{ log.content }}</div>
                <div class="log-meta" v-if="log.participants || log.location">
                  <span v-if="log.participants">参与人：{{ log.participants }}</span>
                  <span v-if="log.location">地点：{{ log.location }}</span>
                </div>
                <div class="log-next" v-if="log.next_plan">
                  <strong>下次计划：</strong>{{ log.next_plan }}
                </div>
                <el-button size="small" type="danger" @click="deleteFollowLog(log.id)" style="margin-top: 8px;">删除</el-button>
              </el-card>
            </el-timeline-item>
          </el-timeline>
          <div v-else class="empty-history">
            <el-empty description="暂无跟进记录" />
          </div>
        </div>
        
        <div class="follow-form">
          <h4>添加跟进记录</h4>
          <el-form :model="followForm" :rules="followRules" ref="followFormRef">
            <el-form-item label="主题" prop="subject">
              <el-input v-model="followForm.subject" placeholder="跟进主题" />
            </el-form-item>
            <el-form-item label="内容" prop="content">
              <el-input v-model="followForm.content" type="textarea" :rows="3" placeholder="跟进内容" />
            </el-form-item>
            <el-form-item label="跟进时间">
              <el-date-picker v-model="followForm.log_time" type="datetime" placeholder="选择跟进时间" />
            </el-form-item>
            <el-form-item label="参与人">
              <el-input v-model="followForm.participants" placeholder="参与人" />
            </el-form-item>
            <el-form-item label="地点">
              <el-input v-model="followForm.location" placeholder="跟进地点" />
            </el-form-item>
            <el-form-item label="下次计划">
              <el-input v-model="followForm.next_plan" type="textarea" :rows="2" placeholder="下次跟进计划" />
            </el-form-item>
          </el-form>
        </div>
      </div>
      
      <template #footer>
        <el-button @click="showFollowModal = false">取消</el-button>
        <el-button type="primary" @click="saveFollow">保存跟进</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showRejectModal" title="处理商机" width="500px" :close-on-click-modal="false">
      <div style="line-height:2">
        <el-radio-group v-model="outcome">
          <el-radio-button label="lost">输单</el-radio-button>
          <el-radio-button label="paused">暂缓</el-radio-button>
          <el-radio-button label="deleted">数据作废</el-radio-button>
        </el-radio-group>
        <el-date-picker v-if="outcome === 'paused'" v-model="reviewDate" value-format="YYYY-MM-DD" placeholder="复查日期" />
        <p style="font-weight:bold;background:#f5f7fa;padding:8px;border-radius:4px">{{ rejectRow?.title }}</p>
        <p style="color:#f56c6c;margin-top:12px">* 请填写处理原因（必填）：</p>
        <el-input v-model="rejectReason" type="textarea" :rows="3"
                  placeholder="例如：重复商机/信息有误/已过期/客户取消/非目标客户等" />
      </div>
      <template #footer>
        <el-button @click="showRejectModal = false">取消</el-button>
        <el-button type="danger" :loading="rejecting" @click="confirmReject">确认处理</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { Plus, Download, Filter } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'
import { useAuthStore } from '../stores/auth'
import { useRoute } from 'vue-router'

const authStore = useAuthStore()
const route = useRoute()
const businessList = ref([])
const customers = ref([])
const users = ref([])
const showAddModal = ref(false)
const formRef = ref(null)

const showFollowModal = ref(false)
const followFormRef = ref(null)
const currentBusiness = ref(null)
const followLogs = ref([])

// 作废相关
const showRejectModal = ref(false)
const outcome = ref('lost')
const reviewDate = ref('')
const rejectRow = ref(null)
const rejectReason = ref('')
const rejecting = ref(false)

const followSearchKeyword = ref('')
const statusFilter = ref('active')
const searchKeyword = ref('')
const probMin = ref(null)
const probMax = ref(null)

const filteredBusiness = computed(() => {
  let result = businessList.value

  if (probMin.value !== null && probMax.value !== null) {
    result = result.filter(b => {
      const prob = b.probability || 0
      return prob >= probMin.value && prob <= probMax.value
    })
  }

  if (searchKeyword.value) {
    const keyword = searchKeyword.value.toLowerCase()
    result = result.filter(b =>
      (b.title && b.title.toLowerCase().includes(keyword)) ||
      (b.customer_name && b.customer_name.toLowerCase().includes(keyword))
    )
  }

  return result
})

const channelSummary = computed(() => {
  const groups = new Map()
  for (const b of filteredBusiness.value) {
    const source = b.source || '未填写'
    if (!groups.has(source)) groups.set(source, {source, count:0, contacted:0, lost:0, won:0, signed:0, remaining:0, weighted:0})
    const group = groups.get(source)
    group.count++
    if (b.first_contact) group.contacted++
    if (b.outcome === 'lost') group.lost++
    if (b.signed_amount > 0) group.won++
    group.signed += Number(b.signed_amount || 0)
    const probability = Number(b.probability || 0)
    if (b.status === 'active' && probability < 100) {
      group.remaining += Number(b.remaining_amount || 0)
      group.weighted += Number(b.remaining_amount || 0) * probability / 100
    }
  }
  return Array.from(groups.values(), g => ({
    ...g, signed:g.signed.toFixed(2), remaining:g.remaining.toFixed(2), weighted:g.weighted.toFixed(2)
  }))
})

const handleSearch = () => {}

const clearProbFilter = () => {
  probMin.value = null
  probMax.value = null
}

const hasProbFilter = computed(() => probMin.value !== null && probMax.value !== null)

const probFilterLabel = computed(() => {
  if (!hasProbFilter.value) return ''
  const stageMap = [
    { min: 0, max: 29, label: '引导需求阶段' },
    { min: 30, max: 59, label: '能力展示阶段' },
    { min: 60, max: 79, label: '方案确定阶段' },
    { min: 80, max: 89, label: '商务谈判阶段' },
    { min: 90, max: 99, label: '合同签订阶段' },
    { min: 100, max: 100, label: '销售实现' }
  ]
  const stage = stageMap.find(s => s.min === probMin.value && s.max === probMax.value)
  return stage ? `${stage.label}（${probMin.value}%-${probMax.value}%）` : `概率${probMin.value}%-${probMax.value}%`
})

const followForm = reactive({
  subject: '',
  content: '',
  log_time: '',
  participants: '',
  location: '',
  next_plan: ''
})

const followRules = {
  subject: [{ required: true, message: '请输入主题', trigger: 'blur' }],
  content: [{ required: true, message: '请输入跟进内容', trigger: 'blur' }]
}

const PROBABILITY_STAGES = {
  0: { label: '引导需求', type: 'info', stage: '引导需求阶段' },
  10: { label: '引导需求', type: 'info', stage: '引导需求阶段' },
  20: { label: '引导需求', type: 'info', stage: '引导需求阶段' },
  30: { label: '引导需求', type: 'info', stage: '引导需求阶段' },
  40: { label: '能力展示', type: 'primary', stage: '能力展示阶段' },
  50: { label: '能力展示', type: 'primary', stage: '能力展示阶段' },
  60: { label: '方案确定', type: 'warning', stage: '方案确定阶段' },
  70: { label: '方案确定', type: 'warning', stage: '方案确定阶段' },
  80: { label: '方案确定', type: 'warning', stage: '方案确定阶段' },
  85: { label: '商务谈判', type: 'danger', stage: '商务谈判阶段' },
  90: { label: '商务谈判', type: 'danger', stage: '商务谈判阶段' },
  95: { label: '合同签订', type: 'success', stage: '合同签订阶段' },
  100: { label: '销售实现', type: 'success', stage: '销售实现' }
}

const businessForm = reactive({
  id: null,
  title: '',
  cust_id: '',
  stakeholder: '',
  amount: 0,
  probability: 0,
  stage: '引导需求阶段',
  predict_date: '',
  industry: '',
  region: '',
  customer_relation: '',
  weekly_plan: '',
  next_week_plan: '',
  plan_week: '',
  owner_id: '',
  note: '',
  ext_data: {}
})

const planHistory = ref([])

const rules = {
  title: [{ required: true, message: '请输入商机名称', trigger: 'blur' }],
  amount: [{ required: true, message: '请输入金额', trigger: 'blur' }]
}

const canEditOwner = () => {
  return authStore.has('data.view_all')
}

// ==================== 自定义字段 ====================
const customFields = ref([])
const showFieldManager = ref(false)
const showFieldForm = ref(false)
const fieldList = ref([])
const fieldForm = reactive({
  id: null, field_name: '', field_type: 'text', optionsText: '',
  required: false, sort_order: 0, is_active: true
})

const fieldTypeLabel = (t) => ({ text: '单行文本', number: '数字', date: '日期', select: '单选', multiselect: '多选' }[t] || t)

const formatCustomValue = (v) => {
  if (v === null || v === undefined || v === '') return ''
  if (Array.isArray(v)) return v.join('、')
  return String(v)
}

const fetchCustomFields = async () => {
  const response = await api.get('/custom-fields', { object_type: 'business' })
  if (response.code === 200) customFields.value = response.data
}

const openFieldManager = async () => {
  showFieldManager.value = true
  const response = await api.get('/custom-fields', { object_type: 'business', include_inactive: '1' })
  if (response.code === 200) fieldList.value = response.data
}

const startAddField = () => {
  Object.assign(fieldForm, { id: null, field_name: '', field_type: 'text', optionsText: '', required: false, sort_order: 0, is_active: true })
  showFieldForm.value = true
}

const startEditField = (row) => {
  Object.assign(fieldForm, {
    id: row.id, field_name: row.field_name, field_type: row.field_type,
    optionsText: (row.options || []).join('\n'), required: row.required,
    sort_order: row.sort_order, is_active: row.is_active
  })
  showFieldForm.value = true
}

const saveField = async () => {
  if (!fieldForm.field_name.trim()) {
    ElMessage.warning('请输入字段名称')
    return
  }
  const isChoice = fieldForm.field_type === 'select' || fieldForm.field_type === 'multiselect'
  const options = isChoice ? fieldForm.optionsText.split('\n').map(s => s.trim()).filter(Boolean) : []
  if (isChoice && !options.length) {
    ElMessage.warning('请配置可选项（每行一个）')
    return
  }
  const payload = {
    object_type: 'business',
    field_name: fieldForm.field_name.trim(),
    field_type: fieldForm.field_type,
    required: fieldForm.required,
    sort_order: fieldForm.sort_order,
    is_active: fieldForm.is_active,
    options
  }
  try {
    const response = fieldForm.id
      ? await api.put(`/custom-fields/${fieldForm.id}`, payload)
      : await api.post('/custom-fields', payload)
    if (response.code === 200) {
      ElMessage.success('保存成功')
      showFieldForm.value = false
      openFieldManager()
      fetchCustomFields()
    } else {
      ElMessage.error(response.message)
    }
  } catch {
    ElMessage.error('保存失败')
  }
}

const removeField = async (row) => {
  try {
    await ElMessageBox.confirm(`确定删除字段「${row.field_name}」吗？历史数据保留但不再展示。`, '提示', { type: 'warning' })
    const response = await api.delete(`/custom-fields/${row.id}`)
    if (response.code === 200) {
      ElMessage.success('删除成功')
      openFieldManager()
      fetchCustomFields()
    } else {
      ElMessage.error(response.message)
    }
  } catch (e) {
    // 用户取消
  }
}

const formatPredictDate = (row) => {
  const date = row.predict_date
  if (!date) return ''
  return date.substring(0, 7)
}

const fetchUsers = async () => {
  const response = await api.get('/users')
  if (response.code === 200) {
    users.value = response.data
  }
}

const formatAmount = (value) => {
  // 按元展示，精确到分
  return Number((value || 0).toFixed(2))
}

const getProbabilityType = (probability) => {
  const stage = PROBABILITY_STAGES[probability]
  return stage ? stage.type : 'info'
}

const getProbabilityLabel = (probability) => {
  const stage = PROBABILITY_STAGES[probability]
  return stage ? stage.label : '引导需求'
}

const onProbabilityChange = (probability) => {
  const stage = PROBABILITY_STAGES[probability]
  if (stage) {
    businessForm.stage = stage.stage
  }
}

const getStageType = (stage) => {
  const types = {
    '引导需求阶段': 'info',
    '能力展示阶段': 'primary',
    '方案确定阶段': 'warning',
    '商务谈判阶段': 'danger',
    '合同签订阶段': 'success',
    '销售实现': 'success'
  }
  return types[stage] || 'info'
}

const fetchBusiness = async () => {
  const response = await api.get('/business', { status: statusFilter.value })
  if (response.code === 200) {
    businessList.value = response.data
  }
}

const fetchCustomers = async (keyword = '') => {
  const response = await api.get('/customers', { keyword })
  if (response.code === 200) {
    customers.value = response.data
  }
}

const searchCustomers = async (keyword) => {
  await fetchCustomers(keyword)
}

const saveBusiness = async () => {
  if (!formRef.value) return
  
  await formRef.value.validate(async (valid) => {
    if (valid) {
      businessForm.amount = (businessForm.amount || 0)
      
      if (!businessForm.id) {
        businessForm.owner_id = authStore.username
      }

      // 始终设 plan_week='auto'，让后端计算正确的周次
      // 避免旧 plan_week 导致 auto_roll 误判过期、清空刚保存的 weekly_plan
      businessForm.plan_week = 'auto'
      
      try {
        let response
        if (businessForm.id) {
          response = await api.put(`/business/${businessForm.id}`, businessForm)
        } else {
          response = await api.post('/business', businessForm)
        }
        if (response.code === 200) {
          ElMessage.success('保存成功')
          showAddModal.value = false
          fetchBusiness()
        } else {
          ElMessage.error(response.message)
        }
      } catch (error) {
        ElMessage.error('保存失败')
      }
    }
  })
}

const addBusiness = () => {
  Object.assign(businessForm, {
    id: null,
    title: '',
    cust_id: '',
    stakeholder: '',
    amount: 0,
    probability: 0,
    stage: '引导需求阶段',
    predict_date: '',
    industry: '',
    region: '',
    customer_relation: '',
    weekly_plan: '',
    next_week_plan: '',
    plan_week: '',
    owner_id: '',
    note: '',
    ext_data: {}
  })
  planHistory.value = []
  showAddModal.value = true
}

const fetchPlanHistory = async (businessId) => {
  const response = await api.get(`/business/${businessId}/plan_history`)
  if (response.code === 200) {
    planHistory.value = response.data
  }
}

const editBusiness = async (row) => {
  const probability = row.probability || 0
  const stage = PROBABILITY_STAGES[probability]?.stage || '引导需求阶段'

  Object.assign(businessForm, {
    id: row.id,
    title: row.title || '',
    cust_id: row.cust_id || '',
    stakeholder: row.stakeholder || '',
    amount: (row.amount || 0),
    probability: probability,
    stage: stage,
    predict_date: row.predict_date || '',
    industry: row.industry || '',
    region: row.region || '',
    customer_relation: row.customer_relation || '',
    weekly_plan: row.weekly_plan || '',
    next_week_plan: row.next_week_plan || '',
    plan_week: row.plan_week || '',
    owner_id: row.owner_id || '',
    note: row.note || ''
  })
  // 拷贝自定义字段，避免表单直接改行数据
  businessForm.ext_data = { ...(row.ext_data || {}) }

  // 编辑时全量加载客户列表，保证「客户/干系人」下拉可直接浏览改选；
  // 若当前客户不在列表中（如曾被关键字搜索过滤），用行数据兜底补一个选项
  await fetchCustomers()
  const options = customers.value
  if (row.cust_id && !options.some(c => c.id === row.cust_id)) {
    options.unshift({ id: row.cust_id, company: row.customer_name || '', name: row.stakeholder || '' })
  }

  showAddModal.value = true
  fetchPlanHistory(row.id)
}

const deleteBusiness = (row) => {
  outcome.value = 'lost'
  reviewDate.value = ''
  rejectRow.value = row
  rejectReason.value = ''
  showRejectModal.value = true
}

const confirmReject = async () => {
  if (!rejectReason.value.trim()) {
    ElMessage.warning('请填写处理原因')
    return
  }
  rejecting.value = true
  try {
    const response = await api.delete(`/business/${rejectRow.value.id}`, {
      data: { reason: rejectReason.value.trim(), outcome: outcome.value, review_date: reviewDate.value }
    })
    if (response.code === 200) {
      ElMessage.success('处理成功')
      showRejectModal.value = false
      fetchBusiness()
    } else {
      ElMessage.error(response.message)
    }
  } catch (error) {
    ElMessage.error('处理失败：' + (error.response?.data?.message || error.message))
  } finally {
    rejecting.value = false
  }
}

const restoreBusiness = async (row) => {
  try {
    await ElMessageBox.confirm('确定要恢复这个商机吗？', '提示', {
      type: 'warning'
    })
    
    const response = await api.put(`/business/${row.id}/restore`)
    if (response.code === 200) {
      ElMessage.success('恢复成功')
      fetchBusiness()
    } else {
      ElMessage.error(response.message)
    }
  } catch (error) {
    ElMessage.info('已取消恢复')
  }
}

const showFollow = async (row) => {
  currentBusiness.value = row
  followLogs.value = []
  followSearchKeyword.value = ''
  showFollowModal.value = true
  await fetchFollowLogs(row.id)
}

const fetchFollowLogs = async (businessId) => {
  try {
    const params = { ref_type: 'business', ref_id: businessId }
    if (followSearchKeyword.value) {
      params.keyword = followSearchKeyword.value
    }
    const response = await api.get('/follow_logs', params)
    if (response.code === 200) {
      followLogs.value = response.data
    } else {
      ElMessage.error('获取跟进记录失败: ' + response.message)
    }
  } catch (error) {
    ElMessage.error('获取跟进记录失败，请稍后重试')
    console.error('fetchFollowLogs error:', error)
  }
}

const handleFollowSearch = () => {
  if (currentBusiness.value) {
    fetchFollowLogs(currentBusiness.value.id)
  }
}

const saveFollow = async () => {
  if (!followFormRef.value || !currentBusiness.value) return
  
  await followFormRef.value.validate(async (valid) => {
    if (valid) {
      try {
        const response = await api.post('/follow_logs', {
          ref_type: 'business',
          ref_id: currentBusiness.value.id,
          ...followForm
        })
        if (response.code === 200) {
          ElMessage.success('跟进记录添加成功')
          await fetchFollowLogs(currentBusiness.value.id)
          Object.assign(followForm, { subject: '', content: '', log_time: '', participants: '', location: '', next_plan: '' })
        } else {
          ElMessage.error(response.message)
        }
      } catch (error) {
        ElMessage.error('保存失败')
      }
    }
  })
}

const deleteFollowLog = async (logId) => {
  try {
    await ElMessageBox.confirm('确定要删除这条跟进记录吗？', '提示', {
      type: 'warning'
    })
    
    const response = await api.delete(`/follow_logs/${logId}`)
    if (response.code === 200) {
      ElMessage.success('删除成功')
      await fetchFollowLogs(currentBusiness.value.id)
    } else {
      ElMessage.error(response.message)
    }
  } catch (error) {
    ElMessage.info('已取消删除')
  }
}

const exportBusiness = () => {
  const data = filteredBusiness.value
  if (data.length === 0) {
    ElMessage.info('暂无数据可导出')
    return
  }

  const exportColumns = [
    { prop: 'title', label: '商机名称' },
    { prop: 'customer_name', label: '客户' },
    { prop: 'stakeholder', label: '干系人' },
    { prop: 'amount', label: '预算(元)' },
    { prop: 'customer_relation', label: '客情关系' },
    { prop: 'probability', label: '项目落实概率(%)' },
    { prop: 'stage', label: '阶段' },
    { prop: 'predict_date', label: '预计成交日期' },
    { prop: 'owner_name', label: '负责人' },
    { prop: 'created_at', label: '创建时间' },
    { prop: 'note', label: '备注' }
  ]

  const escapeCsvValue = (value) => {
    if (value === null || value === undefined) {
      return ''
    }
    let strValue = String(value)
    strValue = strValue.replace(/"/g, '""')
    return `"${strValue}"`
  }

  let csvContent = '\uFEFF' + exportColumns.map(col => escapeCsvValue(col.label)).join(',') + '\n'

  data.forEach(row => {
    const rowData = exportColumns.map(col => {
      let value = row[col.prop]
      if (col.prop === 'amount') {
        value = (value || 0).toFixed(2)
      }
      return escapeCsvValue(value)
    })
    csvContent += rowData.join(',') + '\n'
  })

  const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' })
  const link = document.createElement('a')
  const url = URL.createObjectURL(blob)
  const timestamp = new Date().toISOString().slice(0, 10).replace(/-/g, '')
  link.setAttribute('href', url)
  link.setAttribute('download', `商机列表_${timestamp}.csv`)
  link.style.visibility = 'hidden'
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)

  ElMessage.success('导出成功')
}

onMounted(async () => {
  // 从URL参数获取概率筛选条件（销售漏斗点击跳转）
  const { prob_min, prob_max, id } = route.query
  if (prob_min !== undefined && prob_max !== undefined) {
    probMin.value = Number(prob_min)
    probMax.value = Number(prob_max)
    statusFilter.value = 'active'
  }
  await fetchBusiness()
  fetchCustomers()
  fetchUsers()
  fetchCustomFields()
  // 从线索详情跳转过来时，自动打开对应商机的编辑对话框
  if (id) {
    const target = businessList.value.find(b => b.id === Number(id))
    if (target) {
      editBusiness(target)
    } else {
      ElMessage.info(`未找到商机 #${id}，可能已作废或归属他人`)
    }
  }
})
</script>

<style scoped>
.status-filter {
  width: 150px;
}

.reject-reason-tag {
  display: inline-block;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: middle;
  color: #f56c6c;
  font-size: 12px;
  background: #fef0f0;
  padding: 2px 8px;
  border-radius: 4px;
  margin-right: 8px;
  cursor: help;
}

.prob-filter-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  margin-bottom: 12px;
  background: #fdf6ec;
  border: 1px solid #f5dab1;
  border-radius: 6px;
}

.probability-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.probability-value {
  font-size: 12px;
  font-weight: 600;
  color: #334155;
}

.follow-container {
  max-height: 600px;
  overflow-y: auto;
}

.follow-history {
  margin-bottom: 24px;
}

.follow-history h4,
.follow-form h4 {
  margin-bottom: 16px;
  font-size: 14px;
  font-weight: 600;
  color: #334155;
}

.empty-history {
  padding: 40px 0;
}

.log-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}

.log-user {
  font-weight: 600;
  color: #4ecdc4;
}

.log-time {
  font-size: 12px;
  color: #94a3b8;
}

.log-subject {
  font-weight: 600;
  margin-bottom: 8px;
  color: #334155;
}

.log-content {
  color: #64748b;
  margin-bottom: 8px;
}

.log-meta {
  font-size: 12px;
  color: #94a3b8;
  margin-bottom: 8px;
}

.log-meta span {
  margin-right: 16px;
}

.log-next {
  font-size: 12px;
  color: #10b981;
  background: #f0fdf4;
  padding: 8px;
  border-radius: 6px;
}

.follow-form {
  padding-top: 16px;
  border-top: 1px solid #e2e8f0;
}

.plan-history-section {
  margin-top: 16px;
}

.plan-history-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}

.plan-type {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 6px;
}

.plan-type.weekly {
  background: #ecfeff;
  color: #06b6d4;
}

.plan-type.next_week {
  background: #f0fdf4;
  color: #10b981;
}

.plan-week {
  font-size: 12px;
  color: #94a3b8;
}

.plan-content {
  font-size: 14px;
  color: #334155;
  line-height: 1.6;
}
</style>