<template>
  <div class="project-cost">
    <div class="page-header">
      <h2 class="page-title">项目成本核算</h2>
    </div>

    <div class="toolbar">
      <el-radio-group v-model="statusFilter" size="small" style="margin-right: 10px;">
        <el-radio-button value="all">全部</el-radio-button>
        <el-radio-button value="my_draft">我的草稿</el-radio-button>
        <el-radio-button value="pending_dept">待部门审</el-radio-button>
        <el-radio-button value="pending_finance">待财务审</el-radio-button>
        <el-radio-button value="approved">已终审</el-radio-button>
        <el-radio-button value="rejected">已驳回</el-radio-button>
      </el-radio-group>
      <el-select
        v-model="contractId"
        filterable
        placeholder="请选择项目（合同）"
        style="width: 420px"
        @change="onSelectContract"
      >
        <el-option
          v-for="c in filteredContracts"
          :key="c.id"
          :label="`${c.contract_name}（${c.contract_no || '无编号'}）`"
          :value="c.id"
        >
          <span>{{ c.contract_name }}</span>
          <span style="float: right; color: #909399; font-size: 12px;">
            {{ c.contract_no }}
            <el-tag v-if="c.cost_status && c.cost_status !== 'draft'" :type="statusTagType(c.cost_status)" size="small" style="margin-left:6px;">
              {{ statusLabel(c.cost_status) }}
            </el-tag>
            <span v-if="c.owner_name" style="margin-left: 6px;">· {{ c.owner_name }}</span>
          </span>
        </el-option>
      </el-select>

      <!-- 审批状态 + 操作按钮 -->
      <template v-if="current">
        <el-tag v-if="current.cost_status" :type="statusTagType(current.cost_status)" effect="dark" size="large">
          {{ statusLabel(current.cost_status) }}
        </el-tag>

        <!-- 项目负责人：保存草稿 + 提交审核 -->
        <template v-if="isOwner && canSave && (current.cost_status==='draft' || current.cost_status==='rejected' || !current.cost_status)">
          <el-button type="primary" :loading="saving" @click="save">保存草稿</el-button>
          <el-button type="success" :loading="submitting" @click="handleSubmit">提交审核</el-button>
        </template>

        <!-- 部门负责人审核 -->
        <template v-else-if="isDeptLeader && current.cost_status==='pending_dept'">
          <el-button type="success" :loading="approving" @click="handleDeptApprove">部门审核通过</el-button>
          <el-button type="danger" :loading="rejecting" @click="openRejectDialog('dept')">部门驳回</el-button>
        </template>

        <!-- 财务终审 -->
        <template v-else-if="isFinance && current.cost_status==='pending_finance'">
          <el-button type="success" :loading="approving" @click="handleFinApprove">财务终审通过</el-button>
          <el-button type="danger" :loading="rejecting" @click="openRejectDialog('finance')">财务终审驳回</el-button>
        </template>

        <!-- 审批中只读提示 -->
        <el-tag v-if="isEditLocked" type="info" effect="plain">审批中，仅只读</el-tag>

        <!-- 导出 Excel -->
        <el-button :loading="exporting" @click="handleExport">导出 Excel</el-button>

        <!-- 采购 / 技术外协明细（自动计入实际成本） -->
        <el-button @click="openExternal('procurement')">采购明细</el-button>
        <el-button @click="openExternal('outsource')">技术外协明细</el-button>
        <el-button type="primary" plain @click="openLedger">成本明细账</el-button>
      </template>

      <div v-if="current" class="contract-meta">
        <span>编号：{{ current.contract_no || '—' }}</span>
        <span>客户：{{ current.party_a || '—' }}</span>
        <span>负责人：{{ current.owner_name || current.owner_id || '—' }}</span>
        <span>状态：{{ current.status || '—' }}</span>
      </div>
    </div>

    <!-- 审批轨迹 -->
    <div v-if="current && (current.cost_submitted_by || current.cost_dept_approved_by || current.cost_fin_approved_by)" class="approval-trail">
      <el-timeline>
        <el-timeline-item v-if="current.cost_submitted_by" :timestamp="formatTS(current.cost_submitted_at)" placement="top" color="#e6a23c">
          <b>{{ current.cost_submitted_by }}</b> 提交审核（项目负责人）
        </el-timeline-item>
        <el-timeline-item v-if="current.cost_dept_approved_by" :timestamp="formatTS(current.cost_dept_approved_at)" placement="top" :color="current.cost_dept_reject_reason ? '#f56c6c' : '#67c23a'">
          <b>{{ current.cost_dept_approved_by }}</b>
          <template v-if="current.cost_dept_reject_reason"> 部门驳回：{{ current.cost_dept_reject_reason }}</template>
          <template v-else> 部门审核通过</template>
        </el-timeline-item>
        <el-timeline-item v-if="current.cost_fin_approved_by" :timestamp="formatTS(current.cost_fin_approved_at)" placement="top" :color="current.cost_fin_reject_reason ? '#f56c6c' : '#67c23a'">
          <b>{{ current.cost_fin_approved_by }}</b>
          <template v-if="current.cost_fin_reject_reason"> 财务驳回：{{ current.cost_fin_reject_reason }}</template>
          <template v-else> 财务终审通过</template>
        </el-timeline-item>
      </el-timeline>
    </div>

    <!-- 驳回弹窗 -->
    <el-dialog v-model="rejectDialog" :title="rejectStage==='dept' ? '部门审核驳回' : '财务终审驳回'" width="420px" :close-on-click-modal="false">
      <el-input v-model="rejectReason" type="textarea" :rows="3" placeholder="请填写驳回理由，退回项目负责人修改" maxlength="200" show-word-limit />
      <template #footer>
        <el-button @click="rejectDialog = false">取消</el-button>
        <el-button type="danger" :loading="rejecting" @click="confirmReject">确认驳回</el-button>
      </template>
    </el-dialog>

    <!-- 采购 / 技术外协明细 -->
    <el-dialog
      v-model="extDialog"
      :title="extType === 'procurement' ? '采购明细' : '技术外协明细'"
      width="920px" top="6vh"
    >
      <div class="ext-summary">
        <span>合计金额：<b>¥{{ fmt(extTotals.amount) }}</b></span>
        <span>已付：<b>¥{{ fmt(extTotals.paid) }}</b></span>
        <span class="ext-tip">保存后自动计入实际成本中的「{{ extType === 'procurement' ? '采购费' : '外协费' }}」，项目成本与毛利同步更新</span>
      </div>

      <el-table :data="extList" size="small" border v-loading="extLoading" max-height="320">
        <el-table-column prop="title" label="事项名称" min-width="180" show-overflow-tooltip />
        <el-table-column prop="counterparty" :label="extType === 'procurement' ? '供应商' : '外协单位'" min-width="150" show-overflow-tooltip />
        <el-table-column label="金额(元)" width="120" align="right">
          <template #default="{ row }">{{ fmt(row.amount) }}</template>
        </el-table-column>
        <el-table-column label="已付(元)" width="120" align="right">
          <template #default="{ row }">{{ fmt(row.paid_amount) }}</template>
        </el-table-column>
        <el-table-column label="付款进度" width="100" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="Number(row.paid_amount) >= Number(row.amount) ? 'success' : (Number(row.paid_amount) > 0 ? 'warning' : 'info')" effect="plain">
              {{ Number(row.amount) > 0 ? ((Number(row.paid_amount) / Number(row.amount)) * 100).toFixed(0) : 0 }}%
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="occur_date" label="发生日期" width="110" />
        <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip />
        <el-table-column label="操作" width="110" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="editExtItem(row)">编辑</el-button>
            <el-button link type="danger" @click="deleteExtItem(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="ext-form">
        <el-input v-model="extForm.title" placeholder="事项名称（必填）" style="width: 190px" maxlength="200" />
        <el-input v-model="extForm.counterparty" :placeholder="extType === 'procurement' ? '供应商' : '外协单位'" style="width: 150px" maxlength="200" />
        <el-input-number v-model="extForm.amount" :min="0" :precision="2" :controls="false" placeholder="金额" style="width: 120px" />
        <el-input-number v-model="extForm.paid_amount" :min="0" :precision="2" :controls="false" placeholder="已付" style="width: 110px" />
        <el-date-picker v-model="extForm.occur_date" type="date" value-format="YYYY-MM-DD" placeholder="发生日期" style="width: 140px" />
        <el-input v-model="extForm.remark" placeholder="备注" style="width: 150px" maxlength="500" />
        <el-button type="primary" :loading="extSaving" @click="saveExtItem">{{ extForm.id ? '保存修改' : '添加' }}</el-button>
        <el-button v-if="extForm.id" @click="resetExtForm">取消</el-button>
      </div>
    </el-dialog>

    <!-- 成本明细账（项目开始后的实际成本流水） -->
    <el-dialog v-model="ledgerDialog" title="项目成本明细账" width="1000px" top="5vh">
      <div class="ledger-toolbar">
        <el-date-picker
          v-model="ledgerRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          style="width: 280px"
          @change="loadLedger"
        />
        <el-button @click="clearLedgerRange">全部日期</el-button>
        <span class="ledger-hint">
          项目签订日期：{{ ledgerContract.sign_date || '—' }}
          <template v-if="ledgerContract.contract_no">｜编号：{{ ledgerContract.contract_no }}</template>
        </span>
        <div class="ledger-spacer"></div>
        <el-button :loading="ledgerLoading" @click="loadLedger">刷新</el-button>
        <el-button type="primary" :disabled="!ledgerItems.length" @click="exportLedger">导出 CSV</el-button>
      </div>

      <div class="ledger-summary">
        <div class="ls-card" v-for="c in ledgerCards" :key="c.label">
          <div class="ls-label">{{ c.label }}</div>
          <div class="ls-value">{{ fmt(c.value) }}</div>
        </div>
        <div class="ls-card ls-total">
          <div class="ls-label">累计成本合计</div>
          <div class="ls-value">¥{{ fmt(ledgerSummary.total) }}</div>
        </div>
      </div>

      <el-table
        :data="ledgerItems"
        size="small"
        border
        v-loading="ledgerLoading"
        max-height="440"
        empty-text="所选区间暂无成本记录"
      >
        <el-table-column prop="display_date" label="日期" width="110" />
        <el-table-column prop="category" label="类别" width="110" />
        <el-table-column prop="summary" label="摘要" min-width="260" show-overflow-tooltip />
        <el-table-column label="金额(元)" width="130" align="right">
          <template #default="{ row }">{{ fmt(row.amount) }}</template>
        </el-table-column>
        <el-table-column label="累计(元)" width="140" align="right">
          <template #default="{ row }">
            <span v-if="row.cumulative == null" style="color:#c0c4cc">—</span>
            <span v-else>{{ fmt(row.cumulative) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="已付(元)" width="110" align="right">
          <template #default="{ row }">
            <span v-if="row.paid == null" style="color:#c0c4cc">—</span>
            <span v-else>{{ fmt(row.paid) }}</span>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="ledgerItems.length" class="ledger-foot">
        共 {{ ledgerSummary.item_count }} 条记录，累计成本 <b>¥{{ fmt(ledgerSummary.total) }}</b>
        <template v-if="Number(ledgerSummary.labor_hours) > 0">｜人工工时 {{ ledgerSummary.labor_hours }} 小时</template>
        <template v-if="Number(ledgerSummary.paid_total) > 0">｜采购外协已付 ¥{{ fmt(ledgerSummary.paid_total) }}</template>
        <span class="ledger-tip">人工按月度工时分摊，采购/技术外协按逐笔明细，其余按项目实际成本汇总</span>
      </div>
    </el-dialog>

    <div v-if="!contractId" class="empty-tip">
      <el-empty description="请选择需要进行成本核算的项目（合同）" />
    </div>

    <div v-else class="sheet-wrap" v-loading="loading">
      <div class="sheet-title">软件系统研发任务成本核算</div>
      <div class="sheet-unit">（单位：元）</div>

      <table class="cost-sheet">
        <thead>
          <tr>
            <th class="th-factor" colspan="2">要素</th>
            <th class="th-total" colspan="2">总体情况</th>
            <th class="th-remark" rowspan="2">备注</th>
          </tr>
          <tr>
            <th class="th-sub">大类</th>
            <th class="th-sub">明细</th>
            <th class="th-sub">计划</th>
            <th class="th-sub">实际</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.key">
            <td class="td-cat" :rowspan="row.rowspan" v-if="row.catStart">{{ row.cat }}</td>
            <td class="td-name">{{ row.name }}</td>
            <td class="td-num">
              <el-input-number
                v-if="canEditPlan"
                v-model="form[row.key]"
                :min="0"
                :step="0.01"
                :precision="2"
                :controls="false"
                size="small"
                class="cell-input"
              />
              <span v-else>{{ fmt(form[row.key]) }}</span>
            </td>
            <td class="td-num td-actual">
              <el-input-number
                v-if="canEditActual"
                v-model="actualForm[row.actualKey]"
                :min="0"
                :step="0.01"
                :precision="2"
                :controls="false"
                size="small"
                class="cell-input"
              />
              <span v-else>{{ fmt(actualForm[row.actualKey]) }}</span>
            </td>
            <td class="td-remark">
              <el-input
                v-model="remarks[row.remarkKey]"
                :disabled="!canEditPlan"
                size="small"
                placeholder="—"
                :border="false"
              />
              <div v-if="canEditActual && row.key === 'cost_labor'" class="labor-hours-row">
                <el-input-number v-model="actualRemarks.labor.hours" :min="0" :precision="2" :controls="false" size="small" style="width: 90px" placeholder="工时" />
                <span class="labor-unit">工时</span>
                <el-input v-model="actualRemarks.labor.desc" size="small" placeholder="工时说明（如：前端80h+后端40.5h）" style="flex:1" />
              </div>
              <el-input
                v-else-if="canEditActual"
                v-model="actualRemarks[row.remarkKey].text"
                size="small"
                placeholder="实际备注"
                :border="false"
              />
            </td>
          </tr>
          <tr class="row-sum">
            <td colspan="2">成本合计</td>
            <td class="td-num strong">{{ fmt(totalCost) }}</td>
            <td class="td-num td-actual strong">{{ fmt(actualTotalCost) }}</td>
            <td></td>
          </tr>
          <tr>
            <td colspan="2">投资金额</td>
            <td class="td-num strong">{{ fmt(investment) }}</td>
            <td class="td-num td-actual">—</td>
            <td class="td-remark-light">取合同总额</td>
          </tr>
          <tr>
            <td colspan="2">税费</td>
            <td class="td-num">
              <el-input-number
                v-if="canEditPlan"
                v-model="form.cost_tax"
                :min="0"
                :step="0.01"
                :precision="2"
                :controls="false"
                size="small"
                class="cell-input"
              />
              <span v-else>{{ fmt(form.cost_tax) }}</span>
            </td>
            <td class="td-num td-actual">
              <el-input-number
                v-if="canEditActual"
                v-model="actualForm.actual_cost_tax"
                :min="0"
                :step="0.01"
                :precision="2"
                :controls="false"
                size="small"
                class="cell-input"
              />
              <span v-else>{{ fmt(actualForm.actual_cost_tax) }}</span>
            </td>
            <td class="td-remark">
              <el-input
                v-model="remarks.tax"
                :disabled="!canEditPlan"
                size="small"
                placeholder="如：6%税费"
                :border="false"
              />
            </td>
          </tr>
          <tr class="row-result">
            <td colspan="2">净利润</td>
            <td class="td-num strong" :class="{ neg: netProfit < 0 }">{{ fmt(netProfit) }}</td>
            <td class="td-num td-actual strong" :class="{ neg: actualNetProfit < 0 }">{{ fmt(actualNetProfit) }}</td>
            <td></td>
          </tr>
          <tr class="row-result">
            <td colspan="2">净利润率</td>
            <td class="td-num strong" :class="{ neg: netProfit < 0 }">{{ netMargin }}%</td>
            <td class="td-num td-actual strong" :class="{ neg: actualNetProfit < 0 }">{{ actualNetMargin }}%</td>
            <td></td>
          </tr>
        </tbody>
      </table>

      <div class="sign-row">
        <span>拟制：{{ drafter || '—' }}</span>
        <span>审核：</span>
      </div>
      <div class="sheet-hint">
        说明：成本合计 = 人工费 + 差旅费 + 业务招待费 + 外协费 + 管理费（不含税费）；
        净利润 = 投资金额 − 成本合计 − 税费；净利润率 = 净利润 ÷ 投资金额。金额单位元，精确到分（0.01元）。
      </div>
    </div>
  </div>
</template>

<script setup>
import { useRoute } from 'vue-router'
const route = useRoute()
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'
import { useAuthStore } from '../stores/auth'

const authStore = useAuthStore()
const canEditPlan = authStore.has('workhour.manage') || authStore.has('data.view_all') || authStore.has('cost.plan.manage')
const canEditActual = canEditPlan || authStore.has('cost.actual.manage')
const canSave = canEditPlan || canEditActual

const contracts = ref([])
const contractId = ref(null)
const current = ref(null)
const loading = ref(false)
const saving = ref(false)
const submitting = ref(false)
const approving = ref(false)
const rejecting = ref(false)
const exporting = ref(false)
const statusFilter = ref('all')

// 拟制人：优先取 cost_submitted_by（提交过的），否则 owner_name，否则 owner_id
const drafter = computed(() =>
  current.value?.cost_submitted_by
  || current.value?.owner_name
  || current.value?.owner_id
  || authStore.name
  || authStore.username
  || ''
)

// 驳回弹窗
const rejectDialog = ref(false)
const rejectStage = ref('dept')

// ===== 采购 / 技术外协明细 =====
const extDialog = ref(false)
const extType = ref('procurement')
const extList = ref([])
const extTotals = ref({ amount: 0, paid: 0 })
const extSaving = ref(false)
const extLoading = ref(false)
const extForm = reactive({ id: null, title: '', counterparty: '', amount: 0, paid_amount: 0, occur_date: '', remark: '' })

const resetExtForm = () => Object.assign(extForm, {
  id: null, title: '', counterparty: '', amount: 0, paid_amount: 0, occur_date: '', remark: ''
})

const loadExtList = async () => {
  if (!contractId.value) return
  extLoading.value = true
  try {
    const res = await api.get(`/projects/${contractId.value}/external-costs`, { type: extType.value })
    if (res.code === 200) {
      extList.value = res.data.items || []
      extTotals.value = (res.data.totals || {})[extType.value] || { amount: 0, paid: 0 }
    }
  } finally {
    extLoading.value = false
  }
}

const openExternal = async (type) => {
  if (!current.value) return
  extType.value = type
  resetExtForm()
  extDialog.value = true
  await loadExtList()
}

// 明细保存后同步实际成本（无需重载整个项目，避免丢失未保存的计划成本编辑）
const applyExtTotals = (totals) => {
  if (!totals || !totals.amount) return
  actualForm.actual_cost_procurement = Number(totals.amount.procurement) || 0
  actualForm.actual_cost_outsource = Number(totals.amount.outsource) || 0
}

const saveExtItem = async () => {
  if (!extForm.title.trim()) { ElMessage.warning('请填写事项名称'); return }
  if (!(Number(extForm.amount) > 0)) { ElMessage.warning('请填写金额'); return }
  if (Number(extForm.paid_amount) > Number(extForm.amount)) { ElMessage.warning('已付金额不能大于金额'); return }
  extSaving.value = true
  try {
    const payload = {
      title: extForm.title.trim(),
      counterparty: extForm.counterparty,
      amount: extForm.amount,
      paid_amount: extForm.paid_amount,
      occur_date: extForm.occur_date || null,
      remark: extForm.remark,
    }
    const res = extForm.id
      ? await api.put(`/external-costs/${extForm.id}`, payload)
      : await api.post(`/projects/${contractId.value}/external-costs`, { ...payload, cost_type: extType.value })
    if (res.code === 200) {
      ElMessage.success(extForm.id ? '已保存' : '已添加')
      applyExtTotals(res.data && res.data.totals)
      resetExtForm()
      await loadExtList()
    } else {
      ElMessage.error(res.message || '保存失败')
    }
  } finally {
    extSaving.value = false
  }
}

const editExtItem = (row) => {
  Object.assign(extForm, {
    id: row.id,
    title: row.title || '',
    counterparty: row.counterparty || '',
    amount: Number(row.amount) || 0,
    paid_amount: Number(row.paid_amount) || 0,
    occur_date: row.occur_date || '',
    remark: row.remark || '',
  })
}

const deleteExtItem = async (row) => {
  try {
    await ElMessageBox.confirm(`确认删除「${row.title}」？删除后项目实际成本会自动扣减。`, '提示', { type: 'warning' })
  } catch { return }
  const res = await api.delete(`/external-costs/${row.id}`)
  if (res.code === 200) {
    ElMessage.success('已删除')
    applyExtTotals(res.data && res.data.totals)
    await loadExtList()
  } else {
    ElMessage.error(res.message || '删除失败')
  }
}
const rejectReason = ref('')

// ===== 成本明细账 =====
const ledgerDialog = ref(false)
const ledgerLoading = ref(false)
const ledgerItems = ref([])
const ledgerSummary = ref({})
const ledgerContract = ref({})
const ledgerRange = ref([])

const ledgerCards = computed(() => {
  const s = ledgerSummary.value || {}
  return [
    { label: '人工成本', value: s.labor || 0 },
    { label: '采购费', value: s.procurement || 0 },
    { label: '外协费', value: s.outsource || 0 },
    { label: '差旅费', value: s.travel || 0 },
    { label: '业务招待费', value: s.entertain || 0 },
    { label: '管理费', value: s.manage || 0 },
    { label: '其他费用', value: s.other || 0 },
    { label: '税费', value: s.tax || 0 },
  ]
})

const loadLedger = async () => {
  if (!contractId.value) return
  ledgerLoading.value = true
  try {
    const params = {}
    if (Array.isArray(ledgerRange.value) && ledgerRange.value.length === 2) {
      params.start_date = ledgerRange.value[0]
      params.end_date = ledgerRange.value[1]
    }
    const res = await api.get(`/projects/${contractId.value}/cost-ledger`, params)
    if (res.code === 200) {
      ledgerContract.value = res.data.contract || {}
      ledgerItems.value = res.data.items || []
      ledgerSummary.value = res.data.summary || {}
    } else {
      ElMessage.error(res.message || '加载成本明细账失败')
    }
  } finally {
    ledgerLoading.value = false
  }
}

const openLedger = async () => {
  if (!current.value) return
  const signDate = current.value.sign_date ? String(current.value.sign_date).slice(0, 10) : ''
  const today = new Date().toISOString().slice(0, 10)
  ledgerRange.value = signDate ? [signDate, today] : []
  ledgerContract.value = {}
  ledgerItems.value = []
  ledgerSummary.value = {}
  ledgerDialog.value = true
  await loadLedger()
}

const clearLedgerRange = () => {
  ledgerRange.value = []
  loadLedger()
}

const exportLedger = () => {
  const esc = (v) => `"${String(v == null ? '' : v).replace(/"/g, '""')}"`
  const rows = [['日期', '类别', '摘要', '金额(元)', '累计(元)', '已付(元)']]
  ledgerItems.value.forEach((r) => {
    rows.push([
      r.display_date || '',
      r.category || '',
      r.summary || '',
      Number(r.amount || 0).toFixed(2),
      r.cumulative == null ? '' : Number(r.cumulative).toFixed(2),
      r.paid == null ? '' : Number(r.paid).toFixed(2),
    ])
  })
  rows.push(['', '', '合计', Number(ledgerSummary.value.total || 0).toFixed(2), '',
    Number(ledgerSummary.value.paid_total || 0).toFixed(2)])
  const csv = '\ufeff' + rows.map((r) => r.map(esc).join(',')).join('\r\n')
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `成本明细账_${ledgerContract.value.contract_name || contractId.value}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

// 当前用户角色判断（审批权限）
const isOwner = computed(() => current.value?.owner_id === authStore.username)
const isDeptLeader = computed(() => {
  // 同部门 + 主任；非同部门主任看不到审核按钮
  if (authStore.role !== '主任') return false
  const ownerDept = current.value?.owner_department
  if (!ownerDept) return false
  return authStore.department === ownerDept
})
const isFinance = computed(() => authStore.role === '财务')
const isEditLocked = computed(() => {
  const s = current.value?.cost_status
  return s === 'pending_dept' || s === 'pending_finance' || s === 'approved'
})

const statusLabel = (s) => ({ draft: '草稿', pending_dept: '部门审核中', pending_finance: '财务终审中', approved: '已终审', rejected: '已驳回' }[s] || s || '草稿')
const statusTagType = (s) => ({ draft: 'info', pending_dept: 'warning', pending_finance: 'warning', approved: 'success', rejected: 'danger' }[s] || 'info')
const formatTS = (v) => v ? String(v).replace('T', ' ').slice(0, 19) : ''

const emptyForm = () => ({
  cost_labor: 0,
  cost_travel: 0,
  cost_entertain: 0,
  cost_outsource: 0,
  cost_procurement: 0,
  cost_manage: 0,
  cost_other: 0,
  cost_tax: 0
})
const form = reactive(emptyForm())
const remarks = ref({ labor: '', travel: '', entertain: '', outsource: '', procurement: '', manage: '', other: '', tax: '' })

// 实际成本表单
const emptyActualForm = () => ({
  actual_cost_labor: 0,
  actual_cost_travel: 0,
  actual_cost_entertain: 0,
  actual_cost_outsource: 0,
  actual_cost_procurement: 0,
  actual_cost_manage: 0,
  actual_cost_other: 0,
  actual_cost_tax: 0
})
const actualForm = reactive(emptyActualForm())
const emptyActualRemarks = () => ({
  labor: { hours: 0, desc: '', text: '' },
  travel: { text: '' },
  entertain: { text: '' },
  outsource: { text: '' },
  procurement: { text: '' },
  manage: { text: '' },
  other: { text: '' },
  tax: { text: '' }
})
const actualRemarks = ref(emptyActualRemarks())

// 表格行定义（税费/合计/投资/净利润在表中单独展示）
const rows = [
  { key: 'cost_labor', actualKey: 'actual_cost_labor', name: '人工成本', cat: '直接成本', catStart: true, rowspan: 5, remarkKey: 'labor' },
  { key: 'cost_travel', actualKey: 'actual_cost_travel', name: '差旅费', catStart: false, remarkKey: 'travel' },
  { key: 'cost_entertain', actualKey: 'actual_cost_entertain', name: '业务招待费', catStart: false, remarkKey: 'entertain' },
  { key: 'cost_outsource', actualKey: 'actual_cost_outsource', name: '外协费', catStart: false, remarkKey: 'outsource' },
  { key: 'cost_procurement', actualKey: 'actual_cost_procurement', name: '采购费', catStart: false, remarkKey: 'procurement' },
  { key: 'cost_manage', actualKey: 'actual_cost_manage', name: '管理费', cat: '间接成本', catStart: true, rowspan: 2, remarkKey: 'manage' },
  { key: 'cost_other', actualKey: 'actual_cost_other', name: '其他费用', catStart: false, remarkKey: 'other' }
]

const totalCost = computed(() =>
  Number((form.cost_labor + form.cost_travel + form.cost_entertain
    + form.cost_outsource + form.cost_procurement + form.cost_manage + form.cost_other).toFixed(2)))
const actualTotalCost = computed(() =>
  Number((actualForm.actual_cost_labor + actualForm.actual_cost_travel + actualForm.actual_cost_entertain
    + actualForm.actual_cost_outsource + actualForm.actual_cost_procurement + actualForm.actual_cost_manage + actualForm.actual_cost_other).toFixed(2)))
const investment = computed(() => Number(((current.value?.total_amt || 0)).toFixed(2)))
const netProfit = computed(() => Number((investment.value - totalCost.value - form.cost_tax).toFixed(2)))
const actualNetProfit = computed(() => Number((investment.value - actualTotalCost.value - actualForm.actual_cost_tax).toFixed(2)))
const netMargin = computed(() =>
  investment.value > 0 ? ((netProfit.value / investment.value) * 100).toFixed(2) : '0.00')
const actualNetMargin = computed(() =>
  investment.value > 0 ? ((actualNetProfit.value / investment.value) * 100).toFixed(2) : '0.00')

const fmt = (v) => {
  const n = Number(v || 0)
  return n.toFixed(2)
}

const hasCost = (c) =>
  (Number(c.cost_labor) || 0) + (Number(c.cost_travel) || 0) + (Number(c.cost_entertain) || 0)
  + (Number(c.cost_outsource) || 0) + (Number(c.cost_procurement) || 0) + (Number(c.cost_manage) || 0)
  + (Number(c.cost_other) || 0) + (Number(c.cost_tax) || 0) > 0

// 状态筛选：主任默认看同部门的，财务默认看全部，其他人默认看自己的
const filteredContracts = computed(() => {
  const list = contracts.value
  const s = statusFilter.value
  if (s === 'all') return list
  if (s === 'my_draft') {
    return list.filter(c => c.owner_id === authStore.username && (!c.cost_status || c.cost_status === 'draft'))
  }
  return list.filter(c => c.cost_status === s)
})

const loadContracts = async () => {
  const res = await api.get('/contracts', { page: 1, page_size: 1000 })
  if (res.code === 200) {
    const data = res.data
    let list = Array.isArray(data) ? data : (data.list || data.records || [])
    // 权限过滤：
    // - 财务 / data.view_all / contracts.view_all → 全部
    // - 主任 → 同部门所有（便于看到自己部门的待审合同）
    // - 院长 → 全部
    // - 其他 → 仅自己负责的
    if (authStore.has('data.view_all') || authStore.has('contracts.view_all')
        || authStore.role === '财务' || authStore.role === '院长') {
      // 看全部
    } else if (authStore.role === '主任') {
      list = list.filter(c => c.owner_department === authStore.department)
    } else {
      list = list.filter(c => c.owner_id === authStore.username)
    }
    contracts.value = list
  }
}

const onSelectContract = async (id) => {
  if (!id) return
  loading.value = true
  try {
    const res = await api.get(`/contracts/${id}`)
    if (res.code === 200 && res.data) {
      current.value = res.data
      // 计划成本（按元回填）
      Object.assign(form, {
        cost_labor: (Number(res.data.cost_labor) || 0),
        cost_travel: (Number(res.data.cost_travel) || 0),
        cost_entertain: (Number(res.data.cost_entertain) || 0),
        cost_outsource: (Number(res.data.cost_outsource) || 0),
        cost_procurement: (Number(res.data.cost_procurement) || 0),
        cost_manage: (Number(res.data.cost_manage) || 0),
        cost_other: (Number(res.data.cost_other) || 0),
        cost_tax: (Number(res.data.cost_tax) || 0)
      })
      let rk = {}
      try { rk = res.data.cost_remark ? JSON.parse(res.data.cost_remark) : {} } catch { rk = {} }
      remarks.value = {
        labor: rk.labor || '', travel: rk.travel || '', entertain: rk.entertain || '',
        outsource: rk.outsource || '', procurement: rk.procurement || '',
        manage: rk.manage || '', other: rk.other || '', tax: rk.tax || ''
      }
      // 实际成本（按元回填）
      Object.assign(actualForm, {
        actual_cost_labor: (Number(res.data.actual_cost_labor) || 0),
        actual_cost_travel: (Number(res.data.actual_cost_travel) || 0),
        actual_cost_entertain: (Number(res.data.actual_cost_entertain) || 0),
        actual_cost_outsource: (Number(res.data.actual_cost_outsource) || 0),
        actual_cost_procurement: (Number(res.data.actual_cost_procurement) || 0),
        actual_cost_manage: (Number(res.data.actual_cost_manage) || 0),
        actual_cost_other: (Number(res.data.actual_cost_other) || 0),
        actual_cost_tax: (Number(res.data.actual_cost_tax) || 0)
      })
      // 实际备注 JSON
      const ar = emptyActualRemarks()
      if (res.data.actual_cost_remark) {
        try {
          const rk2 = JSON.parse(res.data.actual_cost_remark)
          for (const k of Object.keys(ar)) {
            const v = rk2[k]
            if (k === 'labor') {
              if (typeof v === 'object' && v !== null) {
                ar.labor = { hours: Number(v.hours) || 0, desc: v.desc || '', text: v.text || '' }
              } else if (typeof v === 'string') {
                ar.labor = { hours: 0, desc: '', text: v }
              }
            } else {
              if (typeof v === 'string') {
                ar[k] = { text: v }
              } else if (typeof v === 'object' && v !== null) {
                ar[k] = { text: v.text || '' }
              }
            }
          }
        } catch { /* 旧格式忽略 */ }
      }
      actualRemarks.value = ar
    }
  } finally {
    loading.value = false
  }
}

const save = async () => {
  if (!contractId.value) return
  // 前端工时校验：人工实际成本 > 0 时工时必须 > 0
  if (canEditActual && actualForm.actual_cost_labor > 0 && (actualRemarks.value.labor.hours || 0) <= 0) {
    ElMessage.warning('人工实际成本大于 0 时，请填写工时')
    return
  }
  saving.value = true
  try {
    const payload = {}
    // 计划列（仅有权限时提交）
    if (canEditPlan) {
      payload.cost_labor = Math.round(form.cost_labor * 100) / 100
      payload.cost_travel = Math.round(form.cost_travel * 100) / 100
      payload.cost_entertain = Math.round(form.cost_entertain * 100) / 100
      payload.cost_outsource = Math.round(form.cost_outsource * 100) / 100
      payload.cost_procurement = Math.round(form.cost_procurement * 100) / 100
      payload.cost_manage = Math.round(form.cost_manage * 100) / 100
      payload.cost_other = Math.round(form.cost_other * 100) / 100
      payload.cost_tax = Math.round(form.cost_tax * 100) / 100
      payload.cost_remark = JSON.stringify(remarks.value)
    }
    // 实际列
    if (canEditActual) {
      payload.actual_cost_labor = Math.round(actualForm.actual_cost_labor * 100) / 100
      payload.actual_cost_travel = Math.round(actualForm.actual_cost_travel * 100) / 100
      payload.actual_cost_entertain = Math.round(actualForm.actual_cost_entertain * 100) / 100
      payload.actual_cost_outsource = Math.round(actualForm.actual_cost_outsource * 100) / 100
      payload.actual_cost_procurement = Math.round(actualForm.actual_cost_procurement * 100) / 100
      payload.actual_cost_manage = Math.round(actualForm.actual_cost_manage * 100) / 100
      payload.actual_cost_other = Math.round(actualForm.actual_cost_other * 100) / 100
      payload.actual_cost_tax = Math.round(actualForm.actual_cost_tax * 100) / 100
      payload.actual_cost_remark = JSON.stringify(actualRemarks.value)
    }
    const res = await api.put(`/contracts/${contractId.value}/cost`, payload)
    if (res.code === 200) {
      ElMessage.success('成本核算保存成功')
      loadContracts()
    } else {
      ElMessage.error(res.message || '保存失败')
    }
  } finally {
    saving.value = false
  }
}

// 审批 & 导出方法
const handleSubmit = async () => {
  submitting.value = true
  try {
    const res = await api.post(`/contracts/${contractId.value}/cost/submit`, {})
    if (res.code === 200) {
      ElMessage.success(res.message || '已提交审核')
      await onSelectContract(contractId.value)
    } else {
      ElMessage.error(res.message || '提交失败')
    }
  } finally { submitting.value = false }
}

const handleDeptApprove = async () => {
  approving.value = true
  try {
    const res = await api.post(`/contracts/${contractId.value}/cost/dept-approve`, {})
    if (res.code === 200) { ElMessage.success(res.message); await onSelectContract(contractId.value) }
    else ElMessage.error(res.message || '审核失败')
  } finally { approving.value = false }
}

const handleFinApprove = async () => {
  approving.value = true
  try {
    const res = await api.post(`/contracts/${contractId.value}/cost/fin-approve`, {})
    if (res.code === 200) { ElMessage.success(res.message); await onSelectContract(contractId.value) }
    else ElMessage.error(res.message || '终审失败')
  } finally { approving.value = false }
}

const openRejectDialog = (stage) => {
  rejectStage.value = stage
  rejectReason.value = ''
  rejectDialog.value = true
}

const confirmReject = async () => {
  if (!rejectReason.value.trim()) { ElMessage.warning('请填写驳回理由'); return }
  rejecting.value = true
  try {
    const ep = rejectStage.value === 'dept' ? 'dept-reject' : 'fin-reject'
    const res = await api.post(`/contracts/${contractId.value}/cost/${ep}`, { reason: rejectReason.value.trim() })
    if (res.code === 200) {
      ElMessage.success(res.message)
      rejectDialog.value = false
      await onSelectContract(contractId.value)
    } else ElMessage.error(res.message || '驳回失败')
  } finally { rejecting.value = false }
}

const handleExport = async () => {
  exporting.value = true
  try {
    const params = {}
    if (contractId.value) params.contract_id = contractId.value
    const blob = await api.get('/contracts/cost/export', params, { responseType: 'blob' })
    if (!(blob instanceof Blob)) { ElMessage.error(blob?.message || '导出失败'); return }
    if (blob.type && blob.type.includes('application/json')) {
      const err = JSON.parse(await blob.text())
      ElMessage.error(err.message || '导出失败')
      return
    }
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `项目成本核算_${current.value?.contract_name || ''}_${new Date().toISOString().slice(0,10)}.xlsx`
    document.body.appendChild(a); a.click(); document.body.removeChild(a)
    URL.revokeObjectURL(url)
    ElMessage.success('导出成功')
  } catch (e) { ElMessage.error('导出失败: ' + (e.message || '')) }
  finally { exporting.value = false }
}

onMounted(async () => {
  await loadContracts()
  const target = contracts.value.find(c => String(c.id) === route.query.contract)
  if (target) {
    contractId.value = target.id
    await onSelectContract(target.id)
  }
})
</script>

<style scoped>
.project-cost {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.contract-meta {
  display: flex;
  gap: 18px;
  color: #606266;
  font-size: 13px;
}

.empty-tip {
  margin-top: 60px;
}

.done-tag {
  margin-left: 6px;
  color: #67c23a;
}

.sheet-wrap {
  background: #fff;
  padding: 28px 36px 24px;
  border: 1px solid #ebeef5;
  border-radius: 6px;
}

.sheet-title {
  text-align: center;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: 2px;
  color: #303133;
}

.sheet-unit {
  text-align: right;
  font-size: 14px;
  color: #606266;
  margin: 6px 0 10px;
}

.cost-sheet {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
}

.cost-sheet th,
.cost-sheet td {
  border: 1px solid #909399;
  padding: 8px 10px;
  font-size: 14px;
  color: #303133;
}

.cost-sheet th {
  background: #f5f7fa;
  font-weight: 600;
  text-align: center;
  padding: 10px;
}

.th-factor { width: 10%; }
.th-total { width: 26%; }
.th-remark { width: 30%; }
.th-sub { width: 13%; font-weight: 500; }

.td-cat {
  text-align: center;
  background: #fafafa;
  font-weight: 500;
}

.td-name {
  text-align: center;
}

.td-num {
  text-align: right;
}

.td-actual {
  text-align: center;
  color: #c0c4cc;
}

.td-remark-light {
  color: #909399;
  font-size: 12px;
}

.td-remark :deep(.el-input__wrapper) {
  padding: 0;
  box-shadow: none !important;
}

.labor-hours-row {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 4px;
}
.labor-unit {
  font-size: 12px;
  color: #909399;
  white-space: nowrap;
}

.cell-input {
  width: 100%;
}

.cell-input :deep(.el-input__inner) {
  text-align: right;
}

.row-sum td {
  background: #fafafa;
}

.row-result td {
  background: #fdf6ec;
}

.strong {
  font-weight: 700;
}

.neg {
  color: #f56c6c;
}

.sign-row {
  display: flex;
  justify-content: space-between;
  margin-top: 22px;
  padding: 0 20px;
  font-size: 14px;
  color: #303133;
}

.sheet-hint {
  margin-top: 14px;
  font-size: 12px;
  color: #909399;
  line-height: 1.7;
}

.approval-trail {
  background: #fafbfc;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 14px 24px;
  font-size: 13px;
}

.approval-trail :deep(.el-timeline-item__timestamp) {
  color: #909399;
  font-size: 12px;
}

.ext-summary {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-bottom: 10px;
  font-size: 13px;
  color: #303133;
}
.ext-summary b { color: #f56c6c; }
.ext-tip { margin-left: auto; color: #909399; font-size: 12px; }
.ext-form {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed #ebeef5;
}

/* 成本明细账 */
.ledger-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}
.ledger-hint { color: #909399; font-size: 12px; }
.ledger-spacer { flex: 1; }
.ledger-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}
.ls-card {
  flex: 1 1 100px;
  min-width: 96px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #f7f8fa;
  border: 1px solid #ebeef5;
}
.ls-card .ls-label { font-size: 12px; color: #909399; }
.ls-card .ls-value { margin-top: 4px; font-size: 15px; font-weight: 600; color: #303133; }
.ls-card.ls-total { background: #fdf6ec; border-color: #f5dab1; }
.ls-card.ls-total .ls-value { color: #e6a23c; }
.ledger-foot {
  margin-top: 10px;
  font-size: 12px;
  color: #606266;
}
.ledger-foot b { color: #f56c6c; }
.ledger-tip { margin-left: 8px; color: #909399; }
</style>
