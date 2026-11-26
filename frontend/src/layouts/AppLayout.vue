<script setup lang="ts">
import { computed, onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { useAuthStore } from "@/stores/auth";
import { useNotificationStore } from "@/stores/notifications";
import { ROLE_LABELS } from "@/utils/format";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const notificationStore = useNotificationStore();

const activeMenu = computed(() => {
  if (route.path.startsWith("/tickets/") && route.path !== "/tickets/new") {
    return "/tickets";
  }
  return route.path;
});

onMounted(() => {
  void notificationStore.refreshUnreadCount();
});

function handleLogout(): void {
  auth.clearSession();
  ElMessage.success("已退出登录");
  void router.push("/login");
}
</script>

<template>
  <el-container class="app-shell">
    <el-aside width="230px" class="app-aside">
      <div class="brand" @click="router.push(auth.defaultHomePath)">
        <div class="brand-mark">TF</div>
        <div>
          <div class="brand-title">TicketFlow</div>
          <div class="brand-sub">IT 服务工单平台</div>
        </div>
      </div>

      <el-menu
        :default-active="activeMenu"
        router
        class="side-menu"
        background-color="#0f172a"
        text-color="#cbd5e1"
        active-text-color="#ffffff"
      >
        <el-menu-item-group title="员工服务">
          <el-menu-item index="/tickets">
            <el-icon><Tickets /></el-icon>
            <span>我的工单</span>
          </el-menu-item>
          <el-menu-item index="/tickets/new">
            <el-icon><DocumentAdd /></el-icon>
            <span>提交工单</span>
          </el-menu-item>
        </el-menu-item-group>

        <el-menu-item-group v-if="auth.isTechnician || auth.isAdmin" title="技术支持">
          <el-menu-item index="/tech/pool">
            <el-icon><Collection /></el-icon>
            <span>待领取池</span>
          </el-menu-item>
          <el-menu-item v-if="auth.isTechnician" index="/tech/workbench">
            <el-icon><Tools /></el-icon>
            <span>处理工作台</span>
          </el-menu-item>
        </el-menu-item-group>

        <el-menu-item-group v-if="auth.isAdmin" title="管理中心">
          <el-menu-item index="/admin/statistics">
            <el-icon><DataAnalysis /></el-icon>
            <span>统计与 SLA</span>
          </el-menu-item>
          <el-menu-item index="/admin/tickets">
            <el-icon><Management /></el-icon>
            <span>工单分配管理</span>
          </el-menu-item>
          <el-menu-item index="/admin/users">
            <el-icon><UserFilled /></el-icon>
            <span>账号与角色</span>
          </el-menu-item>
          <el-menu-item index="/admin/audit-logs">
            <el-icon><List /></el-icon>
            <span>审计日志</span>
          </el-menu-item>
        </el-menu-item-group>

        <el-menu-item-group title="个人中心">
          <el-menu-item index="/notifications">
            <el-icon><Bell /></el-icon>
            <span>通知中心</span>
            <el-badge
              v-if="notificationStore.unreadCount > 0"
              :value="notificationStore.unreadCount"
              :max="99"
              class="menu-badge"
            />
          </el-menu-item>
          <el-menu-item index="/change-password">
            <el-icon><Lock /></el-icon>
            <span>修改密码</span>
          </el-menu-item>
        </el-menu-item-group>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="app-header">
        <div class="header-left">
          <span class="route-title">{{ route.meta.title || "TicketFlow" }}</span>
        </div>

        <div class="header-right">
          <el-badge
            :value="notificationStore.unreadCount"
            :hidden="notificationStore.unreadCount === 0"
            :max="99"
          >
            <el-button circle plain @click="router.push('/notifications')">
              <el-icon><Bell /></el-icon>
            </el-button>
          </el-badge>

          <div v-if="auth.user" class="user-summary">
            <span class="user-name">{{ auth.user.username }}</span>
            <el-tag
              v-for="role in auth.user.roles"
              :key="role"
              size="small"
              effect="plain"
            >
              {{ ROLE_LABELS[role] }}
            </el-tag>
          </div>

          <el-button type="danger" plain size="small" @click="handleLogout">
            退出登录
          </el-button>
        </div>
      </el-header>

      <el-main class="app-main">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
}
.app-aside {
  background-color: #0f172a;
  color: #f8fafc;
  display: flex;
  flex-direction: column;
}
.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 18px 16px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.16);
  cursor: pointer;
}
.brand-mark {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: linear-gradient(135deg, #2563eb, #38bdf8);
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  font-size: 14px;
  color: #ffffff;
}
.brand-title {
  font-size: 16px;
  font-weight: 700;
  line-height: 1.2;
}
.brand-sub {
  font-size: 12px;
  color: #94a3b8;
  margin-top: 2px;
}
.side-menu {
  border-right: none;
  flex: 1;
}
.menu-badge {
  margin-left: auto;
}
.app-header {
  background-color: #ffffff;
  border-bottom: 1px solid var(--tf-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  height: 60px;
}
.route-title {
  font-size: 16px;
  font-weight: 600;
}
.header-right {
  display: flex;
  align-items: center;
  gap: 14px;
}
.user-summary {
  display: flex;
  align-items: center;
  gap: 6px;
}
.user-name {
  font-weight: 600;
  font-size: 14px;
}
.app-main {
  padding: 20px 24px;
  max-width: 1440px;
  width: 100%;
  margin: 0 auto;
}
</style>
