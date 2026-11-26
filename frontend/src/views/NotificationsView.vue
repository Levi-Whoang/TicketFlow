<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { notificationsApi } from "@/api/endpoints";
import type { NotificationItem, NotificationType } from "@/api/types";
import { useNotificationStore } from "@/stores/notifications";
import { formatLocalTime, NOTIFICATION_LABELS } from "@/utils/format";

const router = useRouter();
const notificationStore = useNotificationStore();

const loading = ref(false);
const error = ref<string | null>(null);
const requestId = ref<string | null>(null);
const unreadOnly = ref(false);
const page = ref(1);
const total = ref(0);
const items = ref<NotificationItem[]>([]);

async function loadNotifications(): Promise<void> {
  loading.value = true;
  error.value = null;
  requestId.value = null;
  try {
    const res = await notificationsApi.list({
      page: page.value,
      page_size: 20,
      unread_only: unreadOnly.value || undefined,
    });
    items.value = res.items;
    total.value = res.pagination.total;
    notificationStore.setUnreadCount(res.unread_count);
  } catch (err) {
    error.value = extractErrorMessage(err);
    requestId.value = extractRequestId(err);
  } finally {
    loading.value = false;
  }
}

async function handleMarkRead(item: NotificationItem): Promise<void> {
  if (item.is_read) return;
  try {
    await notificationsApi.markRead(item.id);
    ElMessage.success("已标记为已读");
    await loadNotifications();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  }
}

async function handleMarkAllRead(): Promise<void> {
  try {
    const res = await notificationsApi.markAllRead();
    ElMessage.success(`已将 ${res.updated_count} 条通知标记为已读`);
    await loadNotifications();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  }
}

async function openTicket(item: NotificationItem): Promise<void> {
  if (!item.is_read) {
    try {
      await notificationsApi.markRead(item.id);
      notificationStore.setUnreadCount(notificationStore.unreadCount - 1);
    } catch {
      // 忽略
    }
  }
  await router.push(`/tickets/${item.ticket_id}`);
}

onMounted(() => {
  void loadNotifications();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">站内通知中心</h2>
        <p class="page-subtitle">当前未读通知：{{ notificationStore.unreadCount }} 条</p>
      </div>
      <div class="header-actions">
        <el-checkbox v-model="unreadOnly" @change="page = 1; loadNotifications()">
          仅看未读
        </el-checkbox>
        <el-button
          type="primary"
          plain
          :disabled="notificationStore.unreadCount === 0"
          @click="handleMarkAllRead"
        >
          全部标为已读
        </el-button>
      </div>
    </div>

    <el-card>
      <AsyncStateBox
        :loading="loading"
        :error="error"
        :request-id="requestId"
        :empty="items.length === 0"
        empty-text="暂无站内通知"
        @retry="loadNotifications"
      >
        <el-table :data="items" stripe>
          <el-table-column label="状态" width="85">
            <template #default="{ row }">
              <el-tag :type="row.is_read ? 'info' : 'danger'" size="small">
                {{ row.is_read ? "已读" : "未读" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="110">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">
                {{ NOTIFICATION_LABELS[row.notification_type as NotificationType] }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="内容" min-width="320">
            <template #default="{ row }">
              <div class="notif-title">{{ row.title }}</div>
              <div class="notif-content">{{ row.content }}</div>
            </template>
          </el-table-column>
          <el-table-column label="时间" width="175">
            <template #default="{ row }">{{ formatLocalTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="170" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openTicket(row)">
                查看工单 #{{ row.ticket_id }}
              </el-button>
              <el-button v-if="!row.is_read" link type="success" @click="handleMarkRead(row)">
                标已读
              </el-button>
            </template>
          </el-table-column>
        </el-table>

        <div class="pagination-bar">
          <el-pagination
            background
            layout="total, prev, pager, next"
            :current-page="page"
            :page-size="20"
            :total="total"
            @current-change="(p: number) => { page = p; loadNotifications(); }"
          />
        </div>
      </AsyncStateBox>
    </el-card>
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  align-items: center;
  gap: 14px;
}
.notif-title {
  font-weight: 600;
  margin-bottom: 4px;
}
.notif-content {
  font-size: 13px;
  color: #475569;
  white-space: pre-wrap;
}
</style>
