<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import type { FormInstance, FormRules } from "element-plus";
import { ElMessage } from "element-plus";
import { authApi } from "@/api/endpoints";
import { extractErrorMessage } from "@/api/client";
import { useAuthStore } from "@/stores/auth";

const router = useRouter();
const auth = useAuthStore();

const formRef = ref<FormInstance>();
const submitting = ref(false);
const errorMessage = ref<string | null>(null);

const form = reactive({
  oldPassword: "",
  newPassword: "",
  confirmPassword: "",
});

const rules: FormRules = {
  oldPassword: [
    {
      validator: (_rule, value, callback) => {
        if (!auth.mustChangePassword && !value) {
          callback(new Error("请输入当前旧密码"));
        } else {
          callback();
        }
      },
      trigger: "blur",
    },
  ],
  newPassword: [
    { required: true, message: "请输入新密码", trigger: "blur" },
    { min: 12, max: 128, message: "密码长度需为 12 至 128 个字符", trigger: "blur" },
  ],
  confirmPassword: [
    { required: true, message: "请再次输入新密码", trigger: "blur" },
    {
      validator: (_rule, value, callback) => {
        if (value !== form.newPassword) {
          callback(new Error("两次输入的新密码不一致"));
        } else {
          callback();
        }
      },
      trigger: "blur",
    },
  ],
};

async function handleSubmit(): Promise<void> {
  if (!formRef.value) return;
  const valid = await formRef.value.validate().catch(() => false);
  if (!valid) return;

  submitting.value = true;
  errorMessage.value = null;
  try {
    if (auth.mustChangePassword) {
      await authApi.changeInitialPassword(form.newPassword);
    } else {
      await authApi.changePassword(form.oldPassword, form.newPassword);
    }
    auth.clearSession();
    ElMessage.success("密码修改成功，旧令牌已失效，请使用新密码重新登录");
    await router.replace("/login");
  } catch (err) {
    errorMessage.value = extractErrorMessage(err);
  } finally {
    submitting.value = false;
  }
}
function handleLogout(): void {
  auth.clearSession();
  ElMessage.info("已退出登录，请使用其他账号登录");
  void router.replace("/login");
}
</script>

<template>
  <div class="password-page">
    <el-card class="password-card">
      <template #header>
        <div class="card-header">
          <span>{{ auth.mustChangePassword ? "首次登录强制修改密码" : "修改账号密码" }}</span>
          <el-button
            v-if="!auth.mustChangePassword"
            size="small"
            @click="router.push(auth.defaultHomePath)"
          >
            返回工作台
          </el-button>
          <el-button v-else size="small" type="danger" plain @click="handleLogout">
            退出并切换账号
          </el-button>
        </div>
      </template>

      <el-alert
        v-if="auth.mustChangePassword"
        title="管理员为您设置了初始/临时密码，必须设置 12 位以上新密码并重新登录后方可访问业务页面。"
        type="warning"
        show-icon
        :closable="false"
        class="mb-16"
      />

      <el-alert
        v-if="errorMessage"
        :title="errorMessage"
        type="error"
        show-icon
        :closable="false"
        class="mb-16"
      />

      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        @submit.prevent="handleSubmit"
      >
        <el-form-item v-if="!auth.mustChangePassword" label="当前密码" prop="oldPassword">
          <el-input v-model="form.oldPassword" type="password" show-password />
        </el-form-item>

        <el-form-item label="新密码（12–128 字符）" prop="newPassword">
          <el-input v-model="form.newPassword" type="password" show-password />
        </el-form-item>

        <el-form-item label="确认新密码" prop="confirmPassword">
          <el-input v-model="form.confirmPassword" type="password" show-password />
        </el-form-item>

        <el-button type="primary" native-type="submit" :loading="submitting" class="full-btn">
          确认修改并重新登录
        </el-button>
      </el-form>
    </el-card>
  </div>
</template>

<style scoped>
.password-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}
.password-card {
  width: 100%;
  max-width: 460px;
}
.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
}
.mb-16 {
  margin-bottom: 16px;
}
.full-btn {
  width: 100%;
}
</style>
