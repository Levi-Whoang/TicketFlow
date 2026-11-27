<script setup lang="ts">
import { onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { ticketsApi } from "@/api/endpoints";
import type { TicketPriority, TicketStatus, TicketSummary, TicketType } from "@/api/types";
import { formatLocalTime, PRIORITY_META, STATUS_META, TYPE_LABELS } from "@/utils/format";

const route = useRoute();
const router = useRouter();

const loading = ref(false);
const error = ref<string | null>(null);
const requestId = ref<string | null>(null);
const items = ref<TicketSummary[]>([]);
const total = ref(0);

const filters = reactive<{
  status: TicketStatus | "";
  ticket_type: TicketType | "";
  priority: TicketPriority | "";
  keyword: string;
  createdRange: [Date, Date] | null;
  sort_by: "updated_at" | "created_at" | "priority";
  sort_order: "desc" | "asc";
  page: number;
  page_size: number;
}>({
  status: "",
  ticket_type: "",
  priority: "",
  keyword: "",
  createdRange: null,
  sort_by: "updated_at",
  sort_order: "desc",
  page: 1,
  page_size: 10,
});

function syncFromRouteQuery(): void {
  const q = route.query;
  filters.status = typeof q.status === "string" ? (q.status as TicketStatus | "") : "";
  filters.ticket_type =
    typeof q.ticket_type === "string" ? (q.ticket_type as TicketType | "") : "";
  filters.priority = typeof q.priority === "string" ? (q.priority as TicketPriority | "") : "";
  filters.keyword = typeof q.keyword === "string" ? q.keyword : "";
  const fromDate = typeof q.created_from === "string" ? new Date(q.created_from) : null;
  const toDate = typeof q.created_to === "string" ? new Date(q.created_to) : null;
  filters.createdRange =
    fromDate && toDate && !Number.isNaN(fromDate.getTime()) && !Number.isNaN(toDate.getTime())
      ? [fromDate, toDate]
      : null;
  filters.sort_by =
    q.sort_by === "created_at" || q.sort_by === "priority" ? q.sort_by : "updated_at";
  filters.sort_order = q.sort_order === "asc" ? "asc" : "desc";
  filters.page = Math.max(1, Number(q.page) || 1);
  filters.page_size = Math.min(100, Math.max(1, Number(q.page_size) || 10));
}

function pushQueryToRoute(): void {
  const query: Record<string, string> = {
    page: String(filters.page),
    page_size: String(filters.page_size),
    sort_by: filters.sort_by,
    sort_order: filters.sort_order,
  };
  if (filters.status) query.status = filters.status;
  if (filters.ticket_type) query.ticket_type = filters.ticket_type;
  if (filters.priority) query.priority = filters.priority;
  if (filters.keyword.trim()) query.keyword = filters.keyword.trim();
  if (filters.createdRange?.[0] && filters.createdRange?.[1]) {
    query.created_from = filters.createdRange[0].toISOString();
    query.created_to = filters.createdRange[1].toISOString();
  }
  void router.replace({ query });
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
      keyword: filters.keyword.trim() || undefined,
      created_from: filters.createdRange?.[0]?.toISOString(),
      created_to: filters.createdRange?.[1]?.toISOString(),
      sort_by: filters.sort_by,
      sort_order: filters.sort_order,
      page: filters.page,
      page_size: filters.page_size,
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

function handleSearch(): void {
  filters.page = 1;
  pushQueryToRoute();
}

function handleReset(): void {
  filters.status = "";
  filters.ticket_type = "";
  filters.priority = "";
  filters.keyword = "";
  filters.createdRange = null;
  filters.sort_by = "updated_at";
  filters.sort_order = "desc";
  filters.page = 1;
  pushQueryToRoute();
}

function handlePageChange(page: number): void {
  filters.page = page;
  pushQueryToRoute();
}

watch(
  () => route.query,
  () => {
    syncFromRouteQuery();
    void loadTickets();
  },
);

onMounted(() => {
  syncFromRouteQuery();
  void loadTickets();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">工单列表</h2>
        <p class="page-subtitle">按当前账号权限范围实时查询，筛选与分页状态同步至 URL</p>
      </div>
      <el-button type="primary" @click="router.push('/tickets/new')">
        <el-icon><Plus /></el-icon>
        <span>提交新工单</span>
      </el-button>
    </div>

    <el-card class="filter-card">
      <el-form :inline="true" @submit.prevent="handleSearch">
        <el-form-item label="状态">
          <el-select v-model="filters.status" clearable placeholder="全部状态" style="width: 140px">
            <el-option
              v-for="(meta, key) in STATUS_META"
              :key="key"
              :label="meta.label"
              :value="key"
            />
          </el-select>
        </el-form-item>

        <el-form-item label="类型">
          <el-select
            v-model="filters.ticket_type"
            clearable
            placeholder="全部类型"
            style="width: 130px"
          >
            <el-option
              v-for="(label, key) in TYPE_LABELS"
              :key="key"
              :label="label"
              :value="key"
            />
          </el-select>
        </el-form-item>

        <el-form-item label="优先级">
          <el-select
            v-model="filters.priority"
            clearable
            placeholder="全部优先级"
            style="width: 120px"
          >
            <el-option
              v-for="(meta, key) in PRIORITY_META"
              :key="key"
              :label="meta.label"
              :value="key"
            />
          </el-select>
        </el-form-item>

        <el-form-item label="排序">
          <el-select v-model="filters.sort_by" style="width: 125px">
            <el-option label="按更新时间" value="updated_at" />
            <el-option label="按创建时间" value="created_at" />
            <el-option label="按优先级" value="priority" />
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
          <el-input
            v-model="filters.keyword"
            placeholder="标题或描述"
            clearable
            style="width: 180px"
          />
        </el-form-item>

        <el-form-item>
          <el-button type="primary" native-type="submit">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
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
        <el-table :data="items" stripe style="width: 100%">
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

          <el-table-column label="提交人" width="120">
            <template #default="{ row }">{{ row.submitted_by.username }}</template>
          </el-table-column>

          <el-table-column label="当前处理人" width="120">
            <template #default="{ row }">{{ row.assignee?.username || "未分配" }}</template>
          </el-table-column>

          <el-table-column label="更新时间" width="175">
            <template #default="{ row }">{{ formatLocalTime(row.updated_at) }}</template>
          </el-table-column>

          <el-table-column label="操作" width="90" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="router.push(`/tickets/${row.id}`)">
                查看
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
            @current-change="handlePageChange"
          />
        </div>
      </AsyncStateBox>
    </el-card>
  </div>
</template>
