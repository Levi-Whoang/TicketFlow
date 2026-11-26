<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { FormInstance, FormRules } from "element-plus";
import { ElMessage } from "element-plus";
import { extractErrorMessage } from "@/api/client";
import { useAuthStore } from "@/stores/auth";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

const formRef = ref<FormInstance>();
const submitting = ref(false);
const errorMessage = ref<string | null>(null);

const form = reactive({
  identifier: "",
  password: "",
});

const rules: FormRules = {
  identifier: [{ required: true, message: "请输入用户名或邮箱", trigger: "blur" }],
  password: [{ required: true, message: "请输入登录密码", trigger: "blur" }],
};

async function handleSubmit(): Promise<void> {
  if (!formRef.value) return;
  const valid = await formRef.value.validate().catch(() => false);
  if (!valid) return;

  submitting.value = true;
  errorMessage.value = null;
  try {
    await auth.login(form.identifier.trim(), form.password);
    if (auth.mustChangePassword) {
      ElMessage.warning("首次登录或密码已重置，请先修改密码");
      await router.replace("/change-password");
      return;
    }
    ElMessage.success("登录成功");
    const redirect = typeof route.query.redirect === "string" ? route.query.redirect : null;
    await router.replace(redirect || auth.defaultHomePath);
  } catch (err) {
    errorMessage.value = extractErrorMessage(err);
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="login-page">
    <el-card class="login-card" shadow="always">
      <div class="login-brand">
        <div class="logo-circle">TF</div>
        <h1>TicketFlow</h1>
        <p>企业内部 IT 服务工单与 SLA 流转系统</p>
      </div>

      <el-alert
        v-if="route.query.expired === '1'"
        title="登录状态已失效，请重新登录"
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
        <el-form-item label="用户名或邮箱" prop="identifier">
          <el-input
            v-model="form.identifier"
            placeholder="请输入用户名或企业邮箱"
            autocomplete="username"
            size="large"
          />
        </el-form-item>

        <el-form-item label="密码" prop="password">
          <el-input
            v-model="form.password"
            type="password"
            show-password
            placeholder="请输入密码"
            autocomplete="current-password"
            size="large"
          />
        </el-form-item>

        <el-button
          type="primary"
          size="large"
          native-type="submit"
          :loading="submitting"
          class="submit-btn"
        >
          登录系统
        </el-button>
      </el-form>
    </el-card>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 60%, #0ea5e9 100%);
}
.login-card {
  width: 100%;
  max-width: 420px;
  border-radius: 14px;
  padding: 12px 8px;
}
.login-brand {
  text-align: center;
  margin-bottom: 24px;
}
.logo-circle {
  width: 52px;
  height: 52px;
  border-radius: 14px;
  margin: 0 auto 12px;
  background: linear-gradient(135deg, #2563eb, #38bdf8);
  color: #ffffff;
  font-weight: 800;
  font-size: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.login-brand h1 {
  margin: 0;
  font-size: 24px;
}
.login-brand p {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 13px;
}
.mb-16 {
  margin-bottom: 16px;
}
.submit-btn {
  width: 100%;
  margin-top: 8px;
}
</style>
