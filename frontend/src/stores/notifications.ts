import { ref } from "vue";
import { defineStore } from "pinia";
import { notificationsApi } from "@/api/endpoints";

export const useNotificationStore = defineStore("notifications", () => {
  const unreadCount = ref<number>(0);

  async function refreshUnreadCount(): Promise<void> {
    try {
      const data = await notificationsApi.list({ page: 1, page_size: 1, is_read: false });
      unreadCount.value = data.unread_count;
    } catch {
      // 通知数刷新失败不阻断页面主流程
    }
  }

  function setUnreadCount(count: number): void {
    unreadCount.value = Math.max(0, count);
  }

  function reset(): void {
    unreadCount.value = 0;
  }

  return { unreadCount, refreshUnreadCount, setUnreadCount, reset };
});
