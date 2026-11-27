<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { ticketsApi, usersApi } from "@/api/endpoints";
import type {
  TicketPriority,
  TicketStatus,
  TicketSummary,
  TicketType,
  UserInfo,
} from "@/api/types";
import { formatLocalTime, PRIORITY_META, STATUS_META, TYPE_LABELS } from "@/utils/format";

const router = useRouter();

const loading = ref(false);
const error = ref<string | null>(null);
const requestId = ref<string | null>(null);
const items = ref<TicketSummary[]>([]);
const total = ref(0);
const technicians = ref<UserInfo[]>([]);

const filters = reactive<{
  status: TicketStatus | "";
  ticket_type: TicketType | "";
  priority: TicketPriority | "";
  assignee_id: number | undefined;
  createdRange: [Date, Date] | null;
  keyword: string;
  page: number;
  page_size: number;
}>({
  status: "",
  ticket_type: "",
  priority: "",
  assignee_id: undefined,
  createdRange: null,
  keyword: "",
  page: 1,
  page_size: 15,
});

const assignVisible = ref(false);
const assignMode = ref<"assign" | "transfer">("assign");
const assignTargetTicket = ref<TicketSummary | null>(null);
const assignForm = reactive({
  assigneeId: null as number | null,
  reason: "",
});
const busy = ref(false);

const assignableTechnicians = computed(() => {
  if (assignMode.value === "transfer" && assignTargetTicket.value?.assignee) {
    const currentId = assignTargetTicket.value.assignee.id;
    return technicians.value.filter((tech) => tech.id !== currentId);
  }
  return technicians.value;
});

async function loadTechnicians(): Promise<void> {
  try {
    const res = await usersApi.list(1, 100);
    technicians.value = res.items.filter(
      (u) => u.is_active && u.roles.includes("technician"),
    );
  } catch {
    // 忽略
  }
}

async function loadTickets(): Promise<void> {
  loading.value = true;
  error.value = null;
  requestId.value = null;
  try {
    const res = await ticketsApi.list({
      status: filters.status,
      ticket_type: filters.ticket_type,
      priority: filters.priority,
      assignee_id: filters.assignee_id,
      created_from: filters.createdRange?.[0]?.toISOString(),
      created_to: filters.createdRange?.[1]?.toISOString(),
      keyword: filters.keyword.trim() || undefined,
      page: filters.page,
      page_size: filters.page_size,
      sort_by: "updated_at",
      sort_order: "desc",
    });
    items.value = res.items;
    total.value = res.pagination.total;
  } catch (err) {
    error.value = extractErrorMessage(err);
    requestId.value = extractRequestId(err);
  } finally {
    loading.value = false;
  }
}

function openAssign(row: TicketSummary, mode: "assign" | "transfer"): void {
  assignTargetTicket.value = row;
  assignMode.value = mode;
  assignForm.assigneeId = null;
  assignForm.reason = "";
  assignVisible.value = true;
}

async function submitAssign(): Promise<void> {
  if (!assignTargetTicket.value || !assignForm.assigneeId) {
    ElMessage.warning("请选择目标技术人员");
    return;
  }
  busy.value = true;
  try {
    if (assignMode.value === "assign") {
      await ticketsApi.assign(
        assignTargetTicket.value.id,
        assignForm.assigneeId,
        assignForm.reason.trim(),
      );
      ElMessage.success(`工单 #${assignTargetTicket.value.id} 分配成功`);
    } else {
      await ticketsApi.transfer(
        assignTargetTicket.value.id,
        assignForm.assigneeId,
        assignForm.reason.trim(),
      );
      ElMessage.success(`工单 #${assignTargetTicket.value.id} 转派成功`);
    }
    assignVisible.value = false;
    await loadTickets();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    busy.value = false;
  }
}

async function handleReject(row: TicketSummary): Promise<void> {
  try {
    const { value } = await ElMessageBox.prompt("请填写拒绝原因（必填）", `拒绝工单 #${row.id}`, {
      confirmButtonText: "确认拒绝",
      cancelButtonText: "取消",
      inputType: "textarea",
      inputValidator: (v) => (v && v.trim().length > 0 ? true : "拒绝原因不能为空"),
    });
    busy.value = true;
    await ticketsApi.reject(row.id, value.trim());
    ElMessage.success(`工单 #${row.id} 已拒绝`);
    await loadTickets();
  } catch (err) {
    if (err !== "cancel" && err !== "close") {
      ElMessage.error(extractErrorMessage(err));
    }
  } finally {
    busy.value = false;
  }
}

onMounted(() => {
  void loadTechnicians();
  void loadTickets();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">管理员全量工单调度</h2>
        <p class="page-subtitle">筛选全部未删除工单，执行分配、转派与拒绝操作</p>
      </div>
      <el-button @click="loadTickets">刷新列表</el-button>
    </div>

    <el-card class="filter-card">
      <el-form :inline="true" @submit.prevent="filters.page = 1; loadTickets()">
        <el-form-item label="状态">
          <el-select v-model="filters.status" clearable placeholder="全部" style="width: 135px">
            <el-option
              v-for="(meta, key) in STATUS_META"
              :key="key"
              :label="meta.label"
              :value="key"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="类型">
          <el-select v-model="filters.ticket_type" clearable placeholder="全部" style="width: 125px">
            <el-option
              v-for="(label, key) in TYPE_LABELS"
              :key="key"
              :label="label"
              :value="key"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="filters.priority" clearable placeholder="全部" style="width: 115px">
            <el-option
              v-for="(meta, key) in PRIORITY_META"
              :key="key"
              :label="meta.label"
              :value="key"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="处理人">
          <el-select v-model="filters.assignee_id" clearable placeholder="全部" style="width: 140px">
            <el-option
              v-for="tech in technicians"
              :key="tech.id"
              :label="tech.username"
              :value="tech.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="创建时间">
          <el-date-picker
            v-model="filters.createdRange"
            type="datetimerange"
            range-separator="至"
            start-placeholder="开始时间"
            end-placeholder="结束时间"
            style="width: 340px"
          />
        </el-form-item>
        <el-form-item label="关键词">
          <el-input v-model="filters.keyword" clearable placeholder="标题或描述" style="width: 170px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" native-type="submit">查询</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card>
      <AsyncStateBox
        :loading="loading"
        :error="error"
        :request-id="requestId"
        :empty="items.length === 0"
        empty-text="暂无符合条件的工单"
        @retry="loadTickets"
      >
        <el-table :data="items" stripe>
          <el-table-column prop="id" label="工单号" width="85">
            <template #default="{ row }">
              <span class="mono-text">#{{ row.id }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="标题" min-width="220">
            <template #default="{ row }">
              <el-link type="primary" @click="router.push(`/tickets/${row.id}`)">
                {{ row.title }}
              </el-link>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="100">
            <template #default="{ row }">{{ TYPE_LABELS[row.ticket_type as TicketType] }}</template>
          </el-table-column>
          <el-table-column label="优先级" width="85">
            <template #default="{ row }">
              <el-tag :type="PRIORITY_META[row.priority as TicketPriority].tagType" size="small">
                {{ PRIORITY_META[row.priority as TicketPriority].label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="STATUS_META[row.status as TicketStatus].tagType" size="small">
                {{ STATUS_META[row.status as TicketStatus].label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="提交人" width="110">
            <template #default="{ row }">{{ row.submitted_by.username }}</template>
          </el-table-column>
          <el-table-column label="当前处理人" width="110">
            <template #default="{ row }">{{ row.assignee?.username || "未分配" }}</template>
          </el-table-column>
          <el-table-column label="更新时间" width="170">
            <template #default="{ row }">{{ formatLocalTime(row.updated_at) }}</template>
          </el-table-column>
          <el-table-column label="调度操作" width="210" fixed="right">
            <template #default="{ row }">
              <el-button
                v-if="row.status === 'pending_acceptance' && !row.assignee"
                type="primary"
                size="small"
                @click="openAssign(row, 'assign')"
              >
                分配
              </el-button>
              <el-button
                v-if="row.status === 'pending_acceptance' && !row.assignee"
                type="danger"
                plain
                size="small"
                @click="handleReject(row)"
              >
                拒绝
              </el-button>
              <el-button
                v-if="(row.status === 'assigned' || row.status === 'in_progress') && row.assignee"
                type="warning"
                plain
                size="small"
                @click="openAssign(row, 'transfer')"
              >
                转派
              </el-button>
              <el-button link type="primary" @click="router.push(`/tickets/${row.id}`)">
                详情
              </el-button>
            </template>
          </el-table-column>
        </el-table>

        <div class="pagination-bar">
          <el-pagination
            background
            layout="total, prev, pager, next"
            :current-page="filters.page"
            :page-size="filters.page_size"
            :total="total"
            @current-change="(p: number) => { filters.page = p; loadTickets(); }"
          />
        </div>
      </AsyncStateBox>
    </el-card>

    <el-dialog
      v-model="assignVisible"
      :title="
        assignMode === 'assign'
          ? `分配工单 #${assignTargetTicket?.id ?? ''}`
          : `转派工单 #${assignTargetTicket?.id ?? ''}`
      "
      width="460px"
    >
      <el-form label-position="top">
        <el-form-item label="目标技术人员">
          <el-select v-model="assignForm.assigneeId" placeholder="请选择技术人员" style="width: 100%">
            <el-option
              v-for="tech in assignableTechnicians"
              :key="tech.id"
              :label="`${tech.username} (${tech.email})`"
              :value="tech.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="说明 / 原因（可选）">
          <el-input v-model="assignForm.reason" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="assignVisible = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="submitAssign">确认提交</el-button>
      </template>
    </el-dialog>
  </div>
</template>
