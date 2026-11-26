<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { ticketsApi } from "@/api/endpoints";
import type { TicketPriority, TicketSummary, TicketType } from "@/api/types";
import { useAuthStore } from "@/stores/auth";
import { formatLocalTime, PRIORITY_META, TYPE_LABELS } from "@/utils/format";

const router = useRouter();
const auth = useAuthStore();

const loading = ref(false);
const claimingId = ref<number | null>(null);
const error = ref<string | null>(null);
const requestId = ref<string | null>(null);
const items = ref<TicketSummary[]>([]);
const total = ref(0);

const filters = reactive<{
  ticket_type: TicketType | "";
  priority: TicketPriority | "";
  keyword: string;
  page: number;
  page_size: number;
}>({
  ticket_type: "",
  priority: "",
  keyword: "",
  page: 1,
  page_size: 15,
});

async function loadPool(): Promise<void> {
  loading.value = true;
  error.value = null;
  requestId.value = null;
  try {
    const res = await ticketsApi.listPool({
      ticket_type: filters.ticket_type,
      priority: filters.priority,
      keyword: filters.keyword.trim() || undefined,
      page: filters.page,
      page_size: filters.page_size,
      sort_by: "priority",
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

async function handleClaim(ticketId: number): Promise<void> {
  claimingId.value = ticketId;
  try {
    await ticketsApi.claim(ticketId);
    ElMessage.success(`工单 #${ticketId} 领取成功，正在进入工单详情`);
    await router.push(`/tickets/${ticketId}`);
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
    await loadPool();
  } finally {
    claimingId.value = null;
  }
}

onMounted(() => {
  void loadPool();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">待领取工单池</h2>
        <p class="page-subtitle">默认按紧急优先级倒序展示；并发领取由 MySQL 原子条件更新保证仅一人成功</p>
      </div>
      <el-button @click="loadPool">刷新池列表</el-button>
    </div>

    <el-card class="filter-card">
      <el-form :inline="true" @submit.prevent="filters.page = 1; loadPool()">
        <el-form-item label="类型">
          <el-select v-model="filters.ticket_type" clearable placeholder="全部" style="width: 130px">
            <el-option
              v-for="(label, key) in TYPE_LABELS"
              :key="key"
              :label="label"
              :value="key"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="filters.priority" clearable placeholder="全部" style="width: 120px">
            <el-option
              v-for="(meta, key) in PRIORITY_META"
              :key="key"
              :label="meta.label"
              :value="key"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="关键词">
          <el-input v-model="filters.keyword" clearable placeholder="标题或描述" style="width: 180px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" native-type="submit">筛选</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card>
      <AsyncStateBox
        :loading="loading"
        :error="error"
        :request-id="requestId"
        :empty="items.length === 0"
        empty-text="当前待领取池为空"
        @retry="loadPool"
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
          <el-table-column label="提交人" width="120">
            <template #default="{ row }">{{ row.submitted_by.username }}</template>
          </el-table-column>
          <el-table-column label="提交时间" width="175">
            <template #default="{ row }">{{ formatLocalTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="140" fixed="right">
            <template #default="{ row }">
              <el-button
                v-if="auth.isTechnician"
                type="primary"
                size="small"
                :loading="claimingId === row.id"
                @click="handleClaim(row.id)"
              >
                领取工单
              </el-button>
              <el-button v-else link type="primary" @click="router.push(`/tickets/${row.id}`)">
                去分配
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
            @current-change="(p: number) => { filters.page = p; loadPool(); }"
          />
        </div>
      </AsyncStateBox>
    </el-card>
  </div>
</template>
