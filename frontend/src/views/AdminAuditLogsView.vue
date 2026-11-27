<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { auditLogsApi } from "@/api/endpoints";
import type { AuditLogItem } from "@/api/types";
import { AUDIT_ACTION_OPTIONS, formatLocalTime } from "@/utils/format";

const router = useRouter();
const loading = ref(false);
const error = ref<string | null>(null);
const requestId = ref<string | null>(null);
const items = ref<AuditLogItem[]>([]);
const total = ref(0);

const filters = reactive<{
  ticket_id: string;
  actor_id: string;
  action: string;
  createdRange: [Date, Date] | null;
  page: number;
  page_size: number;
}>({
  ticket_id: "",
  actor_id: "",
  action: "",
  createdRange: null,
  page: 1,
  page_size: 20,
});

function parsePositiveInt(raw: string, label: string): number | undefined | null {
  const trimmed = raw.trim();
  if (!trimmed) return undefined;
  if (!/^[1-9]\d*$/.test(trimmed)) {
    ElMessage.warning(`${label}必须为正整数`);
    return null;
  }
  return Number(trimmed);
}

async function loadLogs(): Promise<void> {
  const ticketId = parsePositiveInt(filters.ticket_id, "工单号");
  if (ticketId === null) return;
  const actorId = parsePositiveInt(filters.actor_id, "操作人 ID");
  if (actorId === null) return;

  loading.value = true;
  error.value = null;
  requestId.value = null;
  try {
    const res = await auditLogsApi.list({
      page: filters.page,
      page_size: filters.page_size,
      ticket_id: ticketId,
      actor_id: actorId,
      action: filters.action || undefined,
      created_from: filters.createdRange?.[0]?.toISOString(),
      created_to: filters.createdRange?.[1]?.toISOString(),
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

onMounted(() => {
  void loadLogs();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">系统只读审计日志</h2>
        <p class="page-subtitle">关键业务操作全量留痕，支持按工单号、操作人与动作检索，禁止修改或删除</p>
      </div>
      <el-button @click="loadLogs">刷新</el-button>
    </div>

    <el-card class="filter-card">
      <el-form :inline="true" @submit.prevent="filters.page = 1; loadLogs()">
        <el-form-item label="工单号">
          <el-input v-model="filters.ticket_id" clearable placeholder="数字 ID" style="width: 120px" />
        </el-form-item>
        <el-form-item label="操作人 ID">
          <el-input v-model="filters.actor_id" clearable placeholder="数字 ID" style="width: 120px" />
        </el-form-item>
        <el-form-item label="动作类型">
          <el-select v-model="filters.action" clearable placeholder="全部动作" style="width: 190px">
            <el-option
              v-for="opt in AUDIT_ACTION_OPTIONS"
              :key="opt.value"
              :label="`${opt.label} (${opt.value})`"
              :value="opt.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="时间范围">
          <el-date-picker
            v-model="filters.createdRange"
            type="datetimerange"
            range-separator="至"
            start-placeholder="开始时间"
            end-placeholder="结束时间"
            style="width: 340px"
          />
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
        empty-text="暂无审计记录"
        @retry="loadLogs"
      >
        <el-table :data="items" stripe size="small">
          <el-table-column prop="id" label="ID" width="80" />
          <el-table-column label="时间" width="170">
            <template #default="{ row }">{{ formatLocalTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="操作人" width="120">
            <template #default="{ row }">
              {{ row.actor_username || (row.actor_id ? `#${row.actor_id}` : "系统") }}
            </template>
          </el-table-column>
          <el-table-column prop="action" label="动作" width="180">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ row.action }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="工单号" width="95">
            <template #default="{ row }">
              <el-link v-if="row.ticket_id" type="primary" @click="router.push(`/tickets/${row.ticket_id}`)">
                #{{ row.ticket_id }}
              </el-link>
              <span v-else>—</span>
            </template>
          </el-table-column>
          <el-table-column prop="reason" label="原因 / 说明" min-width="200">
            <template #default="{ row }">{{ row.reason || "—" }}</template>
          </el-table-column>
          <el-table-column prop="request_id" label="Request ID" width="210">
            <template #default="{ row }">
              <span class="mono-text">{{ row.request_id || "—" }}</span>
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
            @current-change="(p: number) => { filters.page = p; loadLogs(); }"
          />
        </div>
      </AsyncStateBox>
    </el-card>
  </div>
</template>
