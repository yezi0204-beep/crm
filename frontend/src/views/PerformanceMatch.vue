<template>
  <div class="perf-page">
    <div class="page-header">
      <div>
        <h2>🎖️ 业绩智能匹配</h2>
        <p class="subtitle">输入项目需求或上传招标文件，AI 从历史合同库检索并排序可引用的业绩</p>
      </div>
    </div>

    <el-card class="input-card" shadow="never">
      <div class="mode-row">
        <el-radio-group v-model="mode">
          <el-radio-button label="text">需求文本</el-radio-button>
          <el-radio-button label="file">上传招标文件</el-radio-button>
        </el-radio-group>
        <span class="mode-tip">
          {{ mode === 'file' ? '支持 PDF / Word / Excel / TXT，20MB 以内；上传后自动抽取业绩要求并匹配' : '描述项目需求，AI 快速匹配相关业绩' }}
        </span>
      </div>

      <template v-if="mode === 'text'">
        <el-input
          v-model="requirement"
          type="textarea"
          :rows="4"
          maxlength="500"
          show-word-limit
          placeholder="例如：某单位系统集成项目竞标，主要内容为服务器和电脑采购、部署及运维"
        />
        <div class="quick-row">
          <span class="quick-label">示例：</span>
          <el-tag
            v-for="ex in examples"
            :key="ex"
            size="small"
            effect="plain"
            class="quick-tag"
            @click="requirement = ex"
          >{{ ex }}</el-tag>
        </div>
      </template>

      <template v-else>
        <el-upload
          class="upload-zone"
          drag
          :show-file-list="false"
          :http-request="doFileMatch"
          :accept="'.pdf,.docx,.doc,.xls,.xlsx,.txt'"
          :disabled="loading"
        >
          <div class="up-icon">📄</div>
          <div class="up-text">将招标文件拖到此处，或 <em>点击选择文件</em></div>
          <div class="up-hint">自动提取「类似项目业绩」资格/评分要求，再从合同库匹配可引用的历史业绩</div>
        </el-upload>
        <div v-if="uploadedName" class="uploaded-line">
          已解析：<b>{{ uploadedName }}</b>
          <span v-if="result && result.text_len">（正文 {{ result.text_len.toLocaleString() }} 字）</span>
        </div>
      </template>

      <div class="action-row">
        <span class="topn-label">业绩年限</span>
        <el-select v-model="years" style="width: 110px">
          <el-option :value="3" label="近 3 年" />
          <el-option :value="5" label="近 5 年" />
          <el-option :value="0" label="不限" />
        </el-select>
        <span class="topn-label">返回条数</span>
        <el-select v-model="topN" style="width: 96px">
          <el-option :value="5" label="5 条" />
          <el-option :value="10" label="10 条" />
          <el-option :value="20" label="20 条" />
        </el-select>
        <el-button v-if="mode === 'text'" type="primary" :loading="loading" @click="analyze">🤖 开始匹配</el-button>
        <span v-else class="hint">选择文件后自动开始，解析+匹配约 20-60 秒</span>
        <span v-if="mode === 'text'" class="hint">优先匹配非历史合同（执行中 / 已完成），LLM 不可用时自动降级为关键词匹配</span>
      </div>
    </el-card>

    <div v-if="result" class="result-wrap">
      <div class="summary-bar">
        <el-tag :type="result.llm_used ? 'success' : 'warning'" effect="dark" size="small">
          {{ result.llm_used ? 'LLM 语义分析' : '关键词降级匹配' }}
        </el-tag>
        <el-tag v-if="result.years" type="info" size="small" effect="plain">近 {{ result.years }} 年（{{ result.cutoff_date }} 起）</el-tag>
        <el-tag v-else type="info" size="small" effect="plain">不限年限</el-tag>
        <span>历史业绩 {{ result.total_candidates }} 份 → 初筛 {{ result.shortlist_count }} 份 → 命中 <b>{{ result.items.length }}</b> 份</span>
        <span v-if="result.keywords && result.keywords.length" class="kw-line">
          关键词：{{ result.keywords.slice(0, 10).join('、') }}
        </span>
      </div>

      <div v-if="hasExtract" class="extract-card">
        <div class="extract-head">📋 从招标文件中提取的业绩要求</div>
        <ul class="req-list">
          <li v-for="(r, i) in result.extract.performance_requirements" :key="'r' + i">{{ r }}</li>
        </ul>
        <div class="extract-meta">
          <el-tag v-if="result.extract.similar_scope" size="small" effect="plain">类似范围：{{ result.extract.similar_scope }}</el-tag>
          <el-tag v-if="result.extract.min_count" size="small" effect="plain">数量要求：≥{{ result.extract.min_count }} 个</el-tag>
          <el-tag v-if="result.extract.min_amount" size="small" effect="plain">单份金额：≥{{ (result.extract.min_amount / 10000).toFixed(0) }} 万元</el-tag>
        </div>
      </div>

      <el-empty v-if="!result.items.length" description="未匹配到相关业绩，可调整需求描述或放宽年限后重试" />

      <div v-for="(item, idx) in result.items" :key="item.id" class="perf-card">
        <div class="perf-rank">{{ idx + 1 }}</div>
        <div class="perf-main">
          <div class="perf-head">
            <span class="perf-name">{{ item.contract_name }}</span>
            <el-tag size="small" :type="item.status === '已完成' ? 'info' : 'success'" effect="plain">{{ item.status }}</el-tag>
            <el-tag v-if="item.business_type" size="small" effect="plain">{{ item.business_type }}</el-tag>
          </div>
          <div class="perf-meta">
            <span>甲方：{{ item.party_a || item.customer || '-' }}</span>
            <span>金额：¥{{ formatMoney(item.total_amt) }}</span>
            <span>签订：{{ (item.sign_date || '-').slice(0, 10) }}</span>
            <span>编号：{{ item.contract_no || '-' }}</span>
          </div>
          <div v-if="item.business_direction" class="perf-dir">业务方向：{{ item.business_direction }}</div>
          <div class="perf-reason">{{ item.reason || '-' }}</div>
          <div v-if="(item.highlights || []).length" class="perf-highlights">
            <el-tag v-for="h in item.highlights" :key="h" size="small" type="success" effect="plain" class="hl-tag">✓ {{ h }}</el-tag>
          </div>
        </div>
        <div class="perf-score">
          <div class="score-num" :class="scoreClass(item.score)">{{ item.score }}</div>
          <div class="score-text">相关度</div>
          <el-progress :percentage="item.score" :show-text="false"
                       :color="scoreColor(item.score)" :stroke-width="6" style="width: 84px" />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const mode = ref('text')
const requirement = ref('')
const topN = ref(10)
const years = ref(3)
const loading = ref(false)
const result = ref(null)
const uploadedName = ref('')

const examples = [
  '系统集成项目，主要内容为服务器和电脑采购部署',
  '视频监控系统建设与运维服务',
  '数据中心机房改造及设备供货',
  '软件开发与信息化平台建设'
]

const hasExtract = computed(() => {
  const ex = result.value && result.value.extract
  return !!(ex && (ex.performance_requirements || []).length)
})

const formatMoney = (v) => Number(v || 0).toFixed(2)
const scoreColor = (s) => (s >= 80 ? '#22c55e' : s >= 60 ? '#4ecdc4' : s >= 40 ? '#f59e0b' : '#c0c4cc')
const scoreClass = (s) => (s >= 80 ? 'high' : s >= 60 ? 'mid' : 'low')

const analyze = async () => {
  const text = requirement.value.trim()
  if (text.length < 4) {
    ElMessage.warning('请填写招标项目需求（至少 4 个字）')
    return
  }
  loading.value = true
  try {
    const res = await api.post('/performance/match', { requirement: text, top_n: topN.value, years: years.value })
    if (res.code !== 200) {
      ElMessage.error(res.message || '匹配失败')
      return
    }
    result.value = res.data
    if (!res.data.items.length) {
      ElMessage.info('未匹配到相关业绩')
    } else {
      ElMessage.success(`匹配到 ${res.data.items.length} 份相关业绩`)
    }
  } catch (e) {
    ElMessage.error('匹配失败：' + (e.response?.data?.message || e.message))
  } finally {
    loading.value = false
  }
}

const doFileMatch = async (opts) => {
  const file = opts.file
  if (!file) return
  loading.value = true
  uploadedName.value = file.name
  result.value = null
  ElMessage.info('正在解析招标文件并匹配业绩，请稍候…')
  try {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('top_n', String(topN.value))
    fd.append('years', String(years.value))
    const res = await api.longPost('/performance/match-file', fd)
    if (res.code !== 200) {
      ElMessage.error(res.message || '匹配失败')
      return
    }
    result.value = res.data
    if (!res.data.items.length) {
      ElMessage.info('未匹配到相关业绩')
    } else {
      ElMessage.success(`匹配到 ${res.data.items.length} 份相关业绩`)
    }
  } catch (e) {
    ElMessage.error('匹配失败：' + (e.response?.data?.message || e.message))
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.perf-page { padding: 20px; max-width: 1400px; margin: 0 auto; }
.page-header { display: flex; justify-content: space-between; align-items: flex-end; margin-bottom: 16px; }
.page-header h2 { margin: 0 0 6px; font-size: 20px; }
.subtitle { margin: 0; color: #909399; font-size: 13px; }
.input-card { border-radius: 10px; margin-bottom: 18px; }
.mode-row { display: flex; align-items: center; gap: 12px; margin-bottom: 14px; flex-wrap: wrap; }
.mode-tip { color: #909399; font-size: 12px; }
.quick-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
.quick-label { color: #909399; font-size: 13px; }
.quick-tag { cursor: pointer; }
.action-row { display: flex; align-items: center; gap: 12px; margin-top: 14px; flex-wrap: wrap; }
.topn-label { color: #606266; font-size: 13px; }
.hint { color: #a0a4ab; font-size: 12px; }
.upload-zone :deep(.el-upload) { width: 100%; }
.upload-zone :deep(.el-upload-dragger) { padding: 26px 20px; }
.up-icon { font-size: 32px; line-height: 1.2; }
.up-text { color: #606266; font-size: 14px; margin-top: 8px; }
.up-text em { color: #409eff; font-style: normal; }
.up-hint { color: #a0a4ab; font-size: 12px; margin-top: 6px; }
.uploaded-line { margin-top: 10px; color: #606266; font-size: 13px; }
.summary-bar {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  background: #f5f7fa; border-radius: 8px; padding: 10px 14px;
  color: #606266; font-size: 13px; margin-bottom: 14px;
}
.kw-line { color: #909399; }
.extract-card {
  background: #f8fafb; border: 1px solid #e6eef0; border-left: 3px solid #4ecdc4;
  border-radius: 8px; padding: 12px 16px; margin-bottom: 14px;
}
.extract-head { font-weight: 600; font-size: 13px; color: #303133; margin-bottom: 8px; }
.req-list { margin: 0; padding-left: 18px; color: #606266; font-size: 13px; line-height: 1.8; }
.extract-meta { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }
.perf-card {
  display: flex; gap: 16px; background: #fff; border: 1px solid #eef0f3;
  border-radius: 10px; padding: 16px 18px; margin-bottom: 12px;
  transition: box-shadow .2s;
}
.perf-card:hover { box-shadow: 0 4px 16px rgba(0, 0, 0, .06); }
.perf-rank {
  flex: 0 0 30px; height: 30px; border-radius: 50%;
  background: linear-gradient(135deg, #4ecdc4, #44a3aa); color: #fff;
  display: flex; align-items: center; justify-content: center;
  font-weight: 600; font-size: 14px;
}
.perf-main { flex: 1; min-width: 0; }
.perf-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.perf-name { font-weight: 600; font-size: 15px; color: #303133; }
.perf-meta { display: flex; gap: 18px; flex-wrap: wrap; color: #606266; font-size: 13px; margin-top: 8px; }
.perf-dir { color: #909399; font-size: 12px; margin-top: 6px; }
.perf-reason {
  margin-top: 8px; color: #303133; font-size: 13px; line-height: 1.6;
  background: #f8fafb; border-left: 3px solid #4ecdc4; padding: 6px 10px; border-radius: 4px;
}
.perf-highlights { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
.hl-tag { font-size: 12px; }
.perf-score { flex: 0 0 96px; display: flex; flex-direction: column; align-items: center; gap: 4px; }
.score-num { font-size: 26px; font-weight: 700; line-height: 1; }
.score-num.high { color: #22c55e; }
.score-num.mid { color: #4ecdc4; }
.score-num.low { color: #f59e0b; }
.score-text { color: #909399; font-size: 12px; }
</style>
