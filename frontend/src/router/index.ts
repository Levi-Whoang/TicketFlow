import { createRouter, createWebHistory, type RouteRecordRaw } from "vue-router";
import type { RoleCode } from "@/api/types";
import { useAuthStore } from "@/stores/auth";

declare module "vue-router" {
  interface RouteMeta {
    public?: boolean;
    allowPasswordChange?: boolean;
    roles?: RoleCode[];
    title?: string;
  }
}

const routes: RouteRecordRaw[] = [
  {
    path: "/login",
    name: "login",
    component: () => import("@/views/LoginView.vue"),
    meta: { public: true, title: "登录" },
  },
  {
    path: "/change-password",
    name: "change-password",
    component: () => import("@/views/ChangePasswordView.vue"),
    meta: { allowPasswordChange: true, title: "修改密码" },
  },
  {
    path: "/",
    component: () => import("@/layouts/AppLayout.vue"),
    children: [
      {
        path: "",
        name: "home",
        redirect: () => {
          const auth = useAuthStore();
          return auth.defaultHomePath;
        },
      },
      {
        path: "tickets",
        name: "tickets",
        component: () => import("@/views/TicketListView.vue"),
        meta: { roles: ["employee", "technician", "admin"], title: "我的工单" },
      },
      {
        path: "tickets/new",
        name: "ticket-create",
        component: () => import("@/views/TicketCreateView.vue"),
        meta: { roles: ["employee", "technician", "admin"], title: "提交工单" },
      },
      {
        path: "tickets/:id",
        name: "ticket-detail",
        component: () => import("@/views/TicketDetailView.vue"),
        meta: { roles: ["employee", "technician", "admin"], title: "工单详情" },
      },
      {
        path: "tech/pool",
        name: "tech-pool",
        component: () => import("@/views/TechPoolView.vue"),
        meta: { roles: ["technician", "admin"], title: "待领取池" },
      },
      {
        path: "tech/workbench",
        name: "tech-workbench",
        component: () => import("@/views/TechWorkbenchView.vue"),
        meta: { roles: ["technician"], title: "技术员工作台" },
      },
      {
        path: "admin/tickets",
        name: "admin-tickets",
        component: () => import("@/views/AdminTicketsView.vue"),
        meta: { roles: ["admin"], title: "工单管理" },
      },
      {
        path: "admin/users",
        name: "admin-users",
        component: () => import("@/views/AdminUsersView.vue"),
        meta: { roles: ["admin"], title: "账号与角色" },
      },
      {
        path: "admin/statistics",
        name: "admin-statistics",
        component: () => import("@/views/AdminStatsSlaView.vue"),
        meta: { roles: ["admin"], title: "统计与 SLA" },
      },
      {
        path: "admin/audit-logs",
        name: "admin-audit-logs",
        component: () => import("@/views/AdminAuditLogsView.vue"),
        meta: { roles: ["admin"], title: "审计日志" },
      },
      {
        path: "notifications",
        name: "notifications",
        component: () => import("@/views/NotificationsView.vue"),
        meta: { roles: ["employee", "technician", "admin"], title: "通知中心" },
      },
    ],
  },
  {
    path: "/:pathMatch(.*)*",
    redirect: "/",
  },
];

const router = createRouter({
  history: createWebHistory(),
  routes,
});

router.beforeEach(async (to) => {
  const auth = useAuthStore();
  await auth.bootstrap();

  if (to.meta.public) {
    if (auth.isAuthenticated) {
      return auth.defaultHomePath;
    }
    return true;
  }

  if (!auth.isAuthenticated) {
    return { path: "/login", query: { redirect: to.fullPath } };
  }

  if (auth.mustChangePassword && !to.meta.allowPasswordChange) {
    return "/change-password";
  }

  if (to.meta.roles && !auth.hasAnyRole(to.meta.roles)) {
    return auth.defaultHomePath;
  }

  return true;
});

export default router;
