<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { ticketsApi } from "@/api/endpoints";
import type { TicketPriority, TicketStatus, TicketSummary, TicketType } from "@/api/types";
import { useAuthStore } from "@/stores/auth";
import { formatLocalTime, PRIORITY_META, STATUS_META, TYPE_LABELS } from "@/utils/format";

const router = useRouter();
const auth = useAuthStore();

const activeTab = ref<"all" | "assigned" | "in_progress" | "pending_confirmation">("all");
const loading = ref(false);
const busyId = ref<number | null>(null);
const error = ref<string | null>(null);
const requestId = ref<string | null>(null);
const items = ref<TicketSummary[]>([]);
const page = ref(1);
const total = ref(0);

async function loadMyTasks(): Promise<void> {
  if (!auth.user) return;
  loading.value = true;
  error.value = null;
  requestId.value = null;
  try {
    const res = await ticketsApi.list({
      assignee_id: auth.user.id,
      status: activeTab.value === "all" ? "" : activeTab.value,
      page: page.value,
      page_size: 15,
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

async function handleStart(ticketId: number): Promise<void> {
  busyId.value = ticketId;
  try {
    await ticketsApi.start(ticketId);
    ElMessage.success(`工单 #${ticketId} 已开始处理`);
    await loadMyTasks();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    busyId.value = null;
  }
}

async function handleResolve(ticketId: number): Promise<void> {
  try {
    const { value } = await ElMessageBox.prompt("请输入解决说明（必填）", `解决工单 #${ticketId}`, {
      confirmButtonText: "提交解决",
      cancelButtonText: "取消",
      inputType: "textarea",
      inputValidator: (v) => (v && v.trim().length > 0 ? true : "解决说明不能为空"),
    });
    busyId.value = ticketId;
    await ticketsApi.resolve(ticketId, value.trim());
    ElMessage.success(`工单 #${ticketId} 已标记为待确认`);
    await loadMyTasks();
  } catch (err) {
    if (err !== "cancel" && err !== "close") {
      ElMessage.error(extractErrorMessage(err));
    }
  } finally {
    busyId.value = null;
  }
}

onMounted(() => {
  void loadMyTasks();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">技术人员处理工作台</h2>
        <p class="page-subtitle">仅展示当前分配给您负责的工单，支持快捷开始处理、标记解决或进入详情添加备注与公开回复</p>
      </div>
      <div>
        <el-button type="primary" plain @click="router.push('/tech/pool')">前往待领取池</el-button>
        <el-button @click="loadMyTasks">刷新</el-button>
      </div>
    </div>

    <el-card>
      <el-tabs v-model="activeTab" @tab-change="page = 1; loadMyTasks()">
        <el-tab-pane label="全部负责工单" name="all" />
        <el-tab-pane label="待开始（已分配）" name="assigned" />
        <el-tab-pane label="处理中" name="in_progress" />
        <el-tab-pane label="待员工确认" name="pending_confirmation" />
      </el-tabs>

      <AsyncStateBox
        :loading="loading"
        :error="error"
        :request-id="requestId"
        :empty="items.length === 0"
        empty-text="暂无分配给您的工单"
        @retry="loadMyTasks"
      >
        <el-table :data="items" stripe>
          <el-table-column prop="id" label="工单号" width="90">
            <template #default="{ row }">
              <span class="mono-text">#{{ row.id }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="标题" min-width="240">
            <template #default="{ row }">
              <el-link type="primary" @click="router.push(`/tickets/${row.id}`)">
                {{ row.title }}
              </el-link>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="105">
            <template #default="{ row }">{{ TYPE_LABELS[row.ticket_type as TicketType] }}</template>
          </el-table-column>
          <el-table-column label="优先级" width="90">
            <template #default="{ row }">
              <el-tag :type="PRIORITY_META[row.priority as TicketPriority].tagType" size="small">
                {{ PRIORITY_META[row.priority as TicketPriority].label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="105">
            <template #default="{ row }">
              <el-tag :type="STATUS_META[row.status as TicketStatus].tagType" size="small">
                {{ STATUS_META[row.status as TicketStatus].label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="提交人" width="115">
            <template #default="{ row }">{{ row.submitted_by.username }}</template>
          </el-table-column>
          <el-table-column label="更新时间" width="175">
            <template #default="{ row }">{{ formatLocalTime(row.updated_at) }}</template>
          </el-table-column>
          <el-table-column label="快捷操作" width="200" fixed="right">
            <template #default="{ row }">
              <el-button
                v-if="row.status === 'assigned'"
                type="primary"
                size="small"
                :loading="busyId === row.id"
                @click="handleStart(row.id)"
              >
                开始处理
              </el-button>
              <el-button
                v-if="row.status === 'in_progress'"
                type="success"
                size="small"
                :loading="busyId === row.id"
                @click="handleResolve(row.id)"
              >
                标记解决
              </el-button>
              <el-button link type="primary" @click="router.push(`/tickets/${row.id}`)">
                详情/回复
              </el-button>
            </template>
          </el-table-column>
        </el-table>

        <div class="pagination-bar">
          <el-pagination
            background
            layout="total, prev, pager, next"
            :current-page="page"
            :page-size="15"
            :total="total"
            @current-change="(p: number) => { page = p; loadMyTasks(); }"
          />
        </div>
      </AsyncStateBox>
    </el-card>
  </div>
</template>
