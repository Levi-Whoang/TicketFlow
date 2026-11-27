<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { slaRulesApi, statisticsApi } from "@/api/endpoints";
import type {
  SlaRuleItem,
  TechnicianWorkloadItem,
  TicketPriority,
  TicketStatistics,
  TicketType,
} from "@/api/types";
import {
  formatDuration,
  formatRate,
  PRIORITY_META,
  TYPE_LABELS,
} from "@/utils/format";

const statsLoading = ref(false);
const statsError = ref<string | null>(null);
const statsRequestId = ref<string | null>(null);
const ticketStats = ref<TicketStatistics | null>(null);
const ticketCacheStatus = ref<string>("MISS");
const techWorkloads = ref<TechnicianWorkloadItem[]>([]);
const techCacheStatus = ref<string>("MISS");

const statsFilters = reactive<{
  ticket_type: TicketType | "";
  priority: TicketPriority | "";
  createdRange: [Date, Date] | null;
}>({
  ticket_type: "",
  priority: "",
  createdRange: null,
});

const slaLoading = ref(false);
const slaError = ref<string | null>(null);
const slaRules = ref<SlaRuleItem[]>([]);

// SLA 规则新建/编辑对话框
const slaDialogVisible = ref(false);
const editingRule = ref<SlaRuleItem | null>(null);
const slaBusy = ref(false);
const slaForm = reactive<{
  ticket_type: TicketType;
  priority: TicketPriority;
  response_minutes: number;
  resolution_minutes: number;
  warning_before_minutes: number;
  is_enabled: boolean;
}>({
  ticket_type: "fault",
  priority: "medium",
  response_minutes: 30,
  resolution_minutes: 240,
  warning_before_minutes: 10,
  is_enabled: true,
});

async function loadStatistics(): Promise<void> {
  statsLoading.value = true;
  statsError.value = null;
  statsRequestId.value = null;
  try {
    const [tRes, techRes] = await Promise.all([
      statisticsApi.tickets({
        ticket_type: statsFilters.ticket_type,
        priority: statsFilters.priority,
        created_from: statsFilters.createdRange?.[0]?.toISOString(),
        created_to: statsFilters.createdRange?.[1]?.toISOString(),
      }),
      statisticsApi.technicians({
        ticket_type: statsFilters.ticket_type,
        priority: statsFilters.priority,
        created_from: statsFilters.createdRange?.[0]?.toISOString(),
        created_to: statsFilters.createdRange?.[1]?.toISOString(),
      }),
    ]);
    ticketStats.value = tRes.data;
    ticketCacheStatus.value = tRes.cacheStatus;
    techWorkloads.value = techRes.items;
    techCacheStatus.value = techRes.cacheStatus;
  } catch (err) {
    statsError.value = extractErrorMessage(err);
    statsRequestId.value = extractRequestId(err);
  } finally {
    statsLoading.value = false;
  }
}

async function loadSlaRules(): Promise<void> {
  slaLoading.value = true;
  slaError.value = null;
  try {
    const res = await slaRulesApi.list(1, 50);
    slaRules.value = res.items;
  } catch (err) {
    slaError.value = extractErrorMessage(err);
  } finally {
    slaLoading.value = false;
  }
}

function openCreateRule(): void {
  editingRule.value = null;
  slaForm.ticket_type = "fault";
  slaForm.priority = "high";
  slaForm.response_minutes = 30;
  slaForm.resolution_minutes = 240;
  slaForm.warning_before_minutes = 10;
  slaForm.is_enabled = true;
  slaDialogVisible.value = true;
}

function openEditRule(rule: SlaRuleItem): void {
  editingRule.value = rule;
  slaForm.ticket_type = rule.ticket_type;
  slaForm.priority = rule.priority;
  slaForm.response_minutes = rule.response_minutes;
  slaForm.resolution_minutes = rule.resolution_minutes;
  slaForm.warning_before_minutes = rule.warning_before_minutes;
  slaForm.is_enabled = rule.is_enabled;
  slaDialogVisible.value = true;
}

async function submitSlaRule(): Promise<void> {
  slaBusy.value = true;
  try {
    if (editingRule.value) {
      await slaRulesApi.update(editingRule.value.id, {
        response_minutes: slaForm.response_minutes,
        resolution_minutes: slaForm.resolution_minutes,
        warning_before_minutes: slaForm.warning_before_minutes,
        is_enabled: slaForm.is_enabled,
      });
      ElMessage.success("SLA 规则已更新（仅影响后续新建工单）");
    } else {
      await slaRulesApi.create({ ...slaForm });
      ElMessage.success("SLA 规则已创建");
    }
    slaDialogVisible.value = false;
    await loadSlaRules();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    slaBusy.value = false;
  }
}

onMounted(() => {
  void loadStatistics();
  void loadSlaRules();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">统计仪表盘与 SLA 规则配置</h2>
        <p class="page-subtitle">全部统计来自真实 MySQL 聚合与 Redis 缓存接口（不含任何前端静态假数据）</p>
      </div>
      <div class="cache-badges">
        <el-tag :type="ticketCacheStatus === 'HIT' ? 'success' : 'info'" size="small">
          工单统计缓存：{{ ticketCacheStatus }}
        </el-tag>
        <el-tag :type="techCacheStatus === 'HIT' ? 'success' : 'info'" size="small">
          负载统计缓存：{{ techCacheStatus }}
        </el-tag>
        <el-button @click="loadStatistics">刷新统计</el-button>
      </div>
    </div>

    <el-card class="filter-card">
      <el-form :inline="true" @submit.prevent="loadStatistics">
        <el-form-item label="工单类型">
          <el-select v-model="statsFilters.ticket_type" clearable placeholder="全部类型" style="width: 140px">
            <el-option
              v-for="(label, key) in TYPE_LABELS"
              :key="key"
              :label="label"
              :value="key"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="statsFilters.priority" clearable placeholder="全部优先级" style="width: 130px">
            <el-option
              v-for="(meta, key) in PRIORITY_META"
              :key="key"
              :label="meta.label"
              :value="key"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="创建时间">
          <el-date-picker
            v-model="statsFilters.createdRange"
            type="datetimerange"
            range-separator="至"
            start-placeholder="开始时间"
            end-placeholder="结束时间"
            style="width: 340px"
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" native-type="submit">筛选统计</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <AsyncStateBox
      :loading="statsLoading"
      :error="statsError"
      :request-id="statsRequestId"
      @retry="loadStatistics"
    >
      <template v-if="ticketStats">
        <el-row :gutter="16" class="kpi-row">
          <el-col :xs="12" :sm="8" :lg="4">
            <el-card shadow="never" class="kpi-card">
              <div class="kpi-label">工单总量</div>
              <div class="kpi-value">{{ ticketStats.total_tickets }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :lg="4">
            <el-card shadow="never" class="kpi-card">
              <div class="kpi-label">待处理（积压）</div>
              <div class="kpi-value primary">{{ ticketStats.pending_count }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :lg="4">
            <el-card shadow="never" class="kpi-card">
              <div class="kpi-label">待员工确认</div>
              <div class="kpi-value warning">{{ ticketStats.pending_confirmation_count }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :lg="4">
            <el-card shadow="never" class="kpi-card">
              <div class="kpi-label">已关闭</div>
              <div class="kpi-value success">{{ ticketStats.closed_count }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :lg="4">
            <el-card shadow="never" class="kpi-card">
              <div class="kpi-label">当前超时</div>
              <div class="kpi-value danger">{{ ticketStats.overdue_count }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :lg="4">
            <el-card shadow="never" class="kpi-card">
              <div class="kpi-label">综合 SLA 达成率</div>
              <div class="kpi-value">{{ formatRate(ticketStats.sla_compliance_rate) }}</div>
            </el-card>
          </el-col>
        </el-row>

        <el-row :gutter="16" class="mb-16">
          <el-col :xs="24" :lg="12">
            <el-card>
              <template #header><span class="section-title">处理效率与 SLA 明细</span></template>
              <el-descriptions :column="2" border size="small">
                <el-descriptions-item label="平均首次响应时长">
                  {{ formatDuration(ticketStats.avg_first_response_seconds) }}
                </el-descriptions-item>
                <el-descriptions-item label="平均解决时长">
                  {{ formatDuration(ticketStats.avg_resolution_seconds) }}
                </el-descriptions-item>
                <el-descriptions-item label="响应 SLA 达成率">
                  {{ formatRate(ticketStats.response_sla_compliance_rate) }}
                  （{{ ticketStats.response_sla_met }} / {{ ticketStats.response_sla_total }}）
                </el-descriptions-item>
                <el-descriptions-item label="解决 SLA 达成率">
                  {{ formatRate(ticketStats.resolution_sla_compliance_rate) }}
                  （{{ ticketStats.resolution_sla_met }} / {{ ticketStats.resolution_sla_total }}）
                </el-descriptions-item>
                <el-descriptions-item label="已取消 / 已拒绝">
                  {{ ticketStats.cancelled_count }} / {{ ticketStats.rejected_count }}
                </el-descriptions-item>
                <el-descriptions-item label="待受理 / 已分配 / 处理中">
                  {{ ticketStats.pending_acceptance_count }} / {{ ticketStats.assigned_count }} /
                  {{ ticketStats.in_progress_count }}
                </el-descriptions-item>
              </el-descriptions>
            </el-card>
          </el-col>

          <el-col :xs="24" :lg="12">
            <el-card>
              <template #header><span class="section-title">技术员任务负载</span></template>
              <el-table :data="techWorkloads" size="small" stripe>
                <el-table-column prop="username" label="技术员" width="110" />
                <el-table-column prop="active_count" label="在手活跃" width="85" />
                <el-table-column prop="assigned_count" label="已分配" width="75" />
                <el-table-column prop="in_progress_count" label="处理中" width="75" />
                <el-table-column prop="pending_confirmation_count" label="待确认" width="75" />
                <el-table-column prop="closed_count" label="已关闭" width="75" />
                <el-table-column prop="overdue_count" label="超时" width="65" />
                <el-table-column label="均响/均解" min-width="140">
                  <template #default="{ row }">
                    {{ formatDuration(row.avg_first_response_seconds) }} /
                    {{ formatDuration(row.avg_resolution_seconds) }}
                  </template>
                </el-table-column>
              </el-table>
            </el-card>
          </el-col>
        </el-row>
      </template>
    </AsyncStateBox>

    <el-card>
      <template #header>
        <div class="sla-header">
          <span class="section-title">SLA 规则配置（修改仅影响后续新建工单，不回溯已有快照）</span>
          <el-button type="primary" size="small" @click="openCreateRule">新增规则</el-button>
        </div>
      </template>

      <AsyncStateBox
        :loading="slaLoading"
        :error="slaError"
        :empty="slaRules.length === 0"
        @retry="loadSlaRules"
      >
        <el-table :data="slaRules" stripe size="small">
          <el-table-column label="工单类型" width="120">
            <template #default="{ row }">{{ TYPE_LABELS[row.ticket_type as TicketType] }}</template>
          </el-table-column>
          <el-table-column label="优先级" width="100">
            <template #default="{ row }">
              <el-tag :type="PRIORITY_META[row.priority as TicketPriority].tagType" size="small">
                {{ PRIORITY_META[row.priority as TicketPriority].label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="响应时限（分钟）" prop="response_minutes" width="145" />
          <el-table-column label="解决时限（分钟）" prop="resolution_minutes" width="145" />
          <el-table-column label="预警提前量（分钟）" prop="warning_before_minutes" width="160" />
          <el-table-column label="启用状态" width="100">
            <template #default="{ row }">
              <el-tag :type="row.is_enabled ? 'success' : 'info'" size="small">
                {{ row.is_enabled ? "启用" : "停用" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="100">
            <template #default="{ row }">
              <el-button link type="primary" @click="openEditRule(row)">编辑</el-button>
            </template>
          </el-table-column>
        </el-table>
      </AsyncStateBox>
    </el-card>

    <el-dialog
      v-model="slaDialogVisible"
      :title="editingRule ? '编辑 SLA 规则' : '新增 SLA 规则'"
      width="460px"
    >
      <el-form label-position="top">
        <el-form-item label="工单类型">
          <el-select v-model="slaForm.ticket_type" :disabled="Boolean(editingRule)" style="width: 100%">
            <el-option label="故障报修" value="fault" />
            <el-option label="软件申请" value="software" />
            <el-option label="权限申请" value="permission" />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="slaForm.priority" :disabled="Boolean(editingRule)" style="width: 100%">
            <el-option label="低" value="low" />
            <el-option label="中" value="medium" />
            <el-option label="高" value="high" />
            <el-option label="紧急" value="urgent" />
          </el-select>
        </el-form-item>
        <el-form-item label="响应时限（分钟）">
          <el-input-number v-model="slaForm.response_minutes" :min="1" :max="43200" style="width: 100%" />
        </el-form-item>
        <el-form-item label="解决时限（分钟）">
          <el-input-number v-model="slaForm.resolution_minutes" :min="1" :max="43200" style="width: 100%" />
        </el-form-item>
        <el-form-item label="预警提前量（分钟，须小于响应时限）">
          <el-input-number v-model="slaForm.warning_before_minutes" :min="1" :max="43200" style="width: 100%" />
        </el-form-item>
        <el-form-item label="是否启用">
          <el-switch v-model="slaForm.is_enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="slaDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="slaBusy" @click="submitSlaRule">保存规则</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.cache-badges {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.kpi-row {
  margin-bottom: 16px;
}
.kpi-card {
  text-align: center;
  margin-bottom: 8px;
}
.kpi-label {
  font-size: 13px;
  color: #64748b;
}
.kpi-value {
  margin-top: 8px;
  font-size: 26px;
  font-weight: 700;
}
.kpi-value.primary {
  color: #2563eb;
}
.kpi-value.warning {
  color: #d97706;
}
.kpi-value.success {
  color: #16a34a;
}
.kpi-value.danger {
  color: #dc2626;
}
.mb-16 {
  margin-bottom: 16px;
}
.section-title {
  font-weight: 600;
}
.sla-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
</style>
