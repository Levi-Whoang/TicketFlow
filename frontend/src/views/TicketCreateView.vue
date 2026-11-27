<script setup lang="ts">
import { reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import type { FormInstance, FormRules } from "element-plus";
import { ElMessage } from "element-plus";
import { ApiClientError, createIdempotencyKey, extractErrorMessage } from "@/api/client";
import { ticketsApi } from "@/api/endpoints";
import type { TicketPriority, TicketType } from "@/api/types";

const router = useRouter();
const formRef = ref<FormInstance>();
const submitting = ref(false);
const errorMessage = ref<string | null>(null);
const idempotencyKey = ref<string>(createIdempotencyKey("ticket"));
const lastSubmittedFingerprint = ref<string | null>(null);

const form = reactive<{
  title: string;
  ticket_type: TicketType;
  priority: TicketPriority;
  description: string;
}>({
  title: "",
  ticket_type: "fault",
  priority: "medium",
  description: "",
});

function currentPayloadFingerprint(): string {
  return JSON.stringify({
    title: form.title.trim(),
    description: form.description.trim(),
    ticket_type: form.ticket_type,
    priority: form.priority,
  });
}

watch(
  () => [form.title, form.description, form.ticket_type, form.priority],
  () => {
    if (
      lastSubmittedFingerprint.value !== null &&
      currentPayloadFingerprint() !== lastSubmittedFingerprint.value
    ) {
      idempotencyKey.value = createIdempotencyKey("ticket");
      lastSubmittedFingerprint.value = null;
    }
  },
);

const rules: FormRules = {
  title: [
    { required: true, message: "请输入工单标题", trigger: "blur" },
    { max: 200, message: "标题最多 200 个字符", trigger: "blur" },
  ],
  ticket_type: [{ required: true, message: "请选择工单类型", trigger: "change" }],
  priority: [{ required: true, message: "请选择建议优先级", trigger: "change" }],
  description: [
    { required: true, message: "请填写详细问题描述", trigger: "blur" },
    { max: 10000, message: "描述最多 10000 个字符", trigger: "blur" },
  ],
};

async function handleSubmit(): Promise<void> {
  if (!formRef.value) return;
  const valid = await formRef.value.validate().catch(() => false);
  if (!valid) return;

  const fingerprint = currentPayloadFingerprint();
  if (lastSubmittedFingerprint.value !== null && lastSubmittedFingerprint.value !== fingerprint) {
    idempotencyKey.value = createIdempotencyKey("ticket");
  }
  lastSubmittedFingerprint.value = fingerprint;

  submitting.value = true;
  errorMessage.value = null;
  try {
    const created = await ticketsApi.create(
      {
        title: form.title.trim(),
        description: form.description.trim(),
        ticket_type: form.ticket_type,
        priority: form.priority,
      },
      idempotencyKey.value,
    );
    ElMessage.success(`工单 #${created.id} 提交成功`);
    await router.push(`/tickets/${created.id}`);
  } catch (err) {
    errorMessage.value = extractErrorMessage(err);
    // 仅在明确的客户端参数/业务冲突错误（非网络/超时/5xx/429）时轮换幂等键；
    // 网络超时或 5xx 重试必须保留原幂等键，避免重复建单。
    if (
      err instanceof ApiClientError &&
      err.status >= 400 &&
      err.status < 500 &&
      err.status !== 408 &&
      err.status !== 429
    ) {
      idempotencyKey.value = createIdempotencyKey("ticket");
      lastSubmittedFingerprint.value = null;
    }
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">提交 IT 服务工单</h2>
        <p class="page-subtitle">每次提交自动附加唯一幂等键，防止重复创建相同工单</p>
      </div>
      <el-button @click="router.push('/tickets')">返回工单列表</el-button>
    </div>

    <el-card class="form-card">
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
        label-width="110px"
        @submit.prevent="handleSubmit"
      >
        <el-form-item label="工单标题" prop="title">
          <el-input
            v-model="form.title"
            placeholder="简明扼要描述故障、软件或权限需求"
            maxlength="200"
            show-word-limit
          />
        </el-form-item>

        <el-form-item label="工单类型" prop="ticket_type">
          <el-radio-group v-model="form.ticket_type">
            <el-radio-button value="fault">故障报修</el-radio-button>
            <el-radio-button value="software">软件申请</el-radio-button>
            <el-radio-button value="permission">权限申请</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item label="建议优先级" prop="priority">
          <el-select v-model="form.priority" style="width: 220px">
            <el-option label="低（Low）" value="low" />
            <el-option label="中（Medium）" value="medium" />
            <el-option label="高（High）" value="high" />
            <el-option label="紧急（Urgent）" value="urgent" />
          </el-select>
        </el-form-item>

        <el-form-item label="详细描述" prop="description">
          <el-input
            v-model="form.description"
            type="textarea"
            :rows="6"
            placeholder="请说明发生时间、报错信息、设备/账号或期望开通的权限范围"
            maxlength="10000"
            show-word-limit
          />
        </el-form-item>

        <el-form-item>
          <el-button type="primary" native-type="submit" :loading="submitting">
            提交工单
          </el-button>
          <el-button @click="router.push('/tickets')">取消</el-button>
        </el-form-item>
      </el-form>
    </el-card>
  </div>
</template>

<style scoped>
.form-card {
  max-width: 820px;
}
.mb-16 {
  margin-bottom: 16px;
}
</style>
