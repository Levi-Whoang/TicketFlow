<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { usersApi } from "@/api/endpoints";
import type { RoleCode, UserInfo } from "@/api/types";
import { useAuthStore } from "@/stores/auth";
import { formatLocalTime, ROLE_LABELS } from "@/utils/format";

const auth = useAuthStore();

const loading = ref(false);
const error = ref<string | null>(null);
const requestId = ref<string | null>(null);
const items = ref<UserInfo[]>([]);
const page = ref(1);
const total = ref(0);
const busy = ref(false);

// 新建账号对话框
const createVisible = ref(false);
const createForm = reactive<{
  username: string;
  email: string;
  initial_password: string;
  role_code: "employee" | "technician";
}>({
  username: "",
  email: "",
  initial_password: "",
  role_code: "employee",
});

// 角色管理对话框
const roleVisible = ref(false);
const roleTarget = ref<UserInfo | null>(null);
const selectedRoles = ref<RoleCode[]>(["employee"]);

async function loadUsers(): Promise<void> {
  loading.value = true;
  error.value = null;
  requestId.value = null;
  try {
    const res = await usersApi.list(page.value, 20);
    items.value = res.items;
    total.value = res.pagination.total;
  } catch (err) {
    error.value = extractErrorMessage(err);
    requestId.value = extractRequestId(err);
  } finally {
    loading.value = false;
  }
}

function openCreate(): void {
  createForm.username = "";
  createForm.email = "";
  createForm.initial_password = "";
  createForm.role_code = "employee";
  createVisible.value = true;
}

async function submitCreate(): Promise<void> {
  if (!createForm.username.trim() || !createForm.email.trim() || createForm.initial_password.length < 12) {
    ElMessage.warning("请填写用户名、邮箱及 12 位以上初始密码");
    return;
  }
  busy.value = true;
  try {
    await usersApi.create({
      username: createForm.username.trim(),
      email: createForm.email.trim(),
      initial_password: createForm.initial_password,
      role_code: createForm.role_code,
    });
    createVisible.value = false;
    ElMessage.success("账号创建成功（首次登录须改密）");
    await loadUsers();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    busy.value = false;
  }
}

async function toggleStatus(user: UserInfo): Promise<void> {
  const nextActive = !user.is_active;
  const actionLabel = nextActive ? "启用" : "停用";
  try {
    await ElMessageBox.confirm(
      nextActive
        ? `确认启用账号 ${user.username}？停用前的旧令牌仍保持失效。`
        : `确认停用账号 ${user.username}？停用后该账号现有 JWT 将立即失效。`,
      `${actionLabel}账号`,
      { type: nextActive ? "info" : "warning" },
    );
    await usersApi.setStatus(user.id, nextActive);
    ElMessage.success(`账号 ${user.username} 已${actionLabel}`);
    await loadUsers();
  } catch (err) {
    if (err !== "cancel" && err !== "close") {
      ElMessage.error(extractErrorMessage(err));
    }
  }
}

function openRoles(user: UserInfo): void {
  roleTarget.value = user;
  selectedRoles.value = [...user.roles];
  if (!selectedRoles.value.includes("employee")) {
    selectedRoles.value.push("employee");
  }
  roleVisible.value = true;
}

async function submitRoles(): Promise<void> {
  if (!roleTarget.value) return;
  busy.value = true;
  try {
    const roles: RoleCode[] = Array.from(new Set<RoleCode>(["employee", ...selectedRoles.value]));
    await usersApi.setRoles(roleTarget.value.id, roles);
    roleVisible.value = false;
    ElMessage.success("角色集合已更新，下一次请求立即生效");
    await loadUsers();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    busy.value = false;
  }
}

async function handleResetPassword(user: UserInfo): Promise<void> {
  try {
    const { value } = await ElMessageBox.prompt(
      "输入临时密码（12–128 字符），重置后该用户旧令牌立即失效且下次登录须强制改密",
      `重置密码：${user.username}`,
      {
        confirmButtonText: "确认重置",
        cancelButtonText: "取消",
        inputType: "password",
        inputValidator: (v) => (v && v.length >= 12 ? true : "临时密码至少需要 12 个字符"),
      },
    );
    await usersApi.resetPassword(user.id, value);
    ElMessage.success(`已为 ${user.username} 重置临时密码`);
    await loadUsers();
  } catch (err) {
    if (err !== "cancel" && err !== "close") {
      ElMessage.error(extractErrorMessage(err));
    }
  }
}

onMounted(() => {
  void loadUsers();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">账号与角色管理</h2>
        <p class="page-subtitle">支持建号、启停（触发令牌失效）、多角色并集授予与管理员重置密码，绝不暴露密码哈希</p>
      </div>
      <el-button type="primary" @click="openCreate">
        <el-icon><Plus /></el-icon>
        <span>新建账号</span>
      </el-button>
    </div>

    <el-card>
      <AsyncStateBox
        :loading="loading"
        :error="error"
        :request-id="requestId"
        :empty="items.length === 0"
        @retry="loadUsers"
      >
        <el-table :data="items" stripe>
          <el-table-column prop="id" label="ID" width="75" />
          <el-table-column prop="username" label="用户名" width="140" />
          <el-table-column prop="email" label="邮箱" min-width="200" />
          <el-table-column label="角色集合" width="210">
            <template #default="{ row }">
              <div class="role-tags">
                <el-tag
                  v-for="r in row.roles as RoleCode[]"
                  :key="r"
                  size="small"
                  :type="r === 'admin' ? 'danger' : r === 'technician' ? 'primary' : 'info'"
                >
                  {{ ROLE_LABELS[r] }}
                </el-tag>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag :type="row.is_active ? 'success' : 'danger'" size="small">
                {{ row.is_active ? "启用" : "停用" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="首次改密" width="95">
            <template #default="{ row }">
              <el-tag :type="row.must_change_password ? 'warning' : 'info'" size="small" effect="plain">
                {{ row.must_change_password ? "待改密" : "已完成" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="最近登录" width="170">
            <template #default="{ row }">{{ formatLocalTime(row.last_login_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="240" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openRoles(row)">角色</el-button>
              <el-button link type="warning" @click="handleResetPassword(row)">重置密码</el-button>
              <el-button
                link
                :type="row.is_active ? 'danger' : 'success'"
                :disabled="row.is_active && auth.user?.id === row.id"
                @click="toggleStatus(row)"
              >
                {{ row.is_active ? "停用" : "启用" }}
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
            @current-change="(p: number) => { page = p; loadUsers(); }"
          />
        </div>
      </AsyncStateBox>
    </el-card>

    <el-dialog v-model="createVisible" title="新建员工 / 技术人员账号" width="460px">
      <el-form label-position="top">
        <el-form-item label="用户名">
          <el-input v-model="createForm.username" placeholder="例如 zhangsan" />
        </el-form-item>
        <el-form-item label="企业邮箱">
          <el-input v-model="createForm.email" placeholder="例如 zhangsan@ticketflow.com" />
        </el-form-item>
        <el-form-item label="初始密码（12–128 字符）">
          <el-input v-model="createForm.initial_password" type="password" show-password />
        </el-form-item>
        <el-form-item label="账号类型">
          <el-radio-group v-model="createForm.role_code">
            <el-radio value="employee">普通员工</el-radio>
            <el-radio value="technician">技术人员（自动包含员工基础角色）</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="submitCreate">创建账号</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="roleVisible" :title="`设置角色：${roleTarget?.username ?? ''}`" width="420px">
      <el-checkbox-group v-model="selectedRoles">
        <el-checkbox value="employee" disabled>员工（基础角色不可撤销）</el-checkbox>
        <el-checkbox value="technician">技术人员</el-checkbox>
        <el-checkbox value="admin" :disabled="roleTarget?.id === auth.user?.id">
          管理员{{ roleTarget?.id === auth.user?.id ? "（不可撤销自身管理员角色）" : "" }}
        </el-checkbox>
      </el-checkbox-group>
      <template #footer>
        <el-button @click="roleVisible = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="submitRoles">保存角色</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.role-tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
</style>
