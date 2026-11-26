<script setup lang="ts">
defineProps<{
  loading: boolean;
  error?: string | null;
  requestId?: string | null;
  empty?: boolean;
  emptyText?: string;
}>();

const emit = defineEmits<{
  retry: [];
}>();
</script>

<template>
  <div class="async-state-box">
    <div v-if="loading" class="state-loading">
      <el-skeleton :rows="5" animated />
    </div>

    <div v-else-if="error" class="state-error">
      <el-alert
        :title="error"
        type="error"
        show-icon
        :closable="false"
      >
        <template #default>
          <div class="error-extra">
            <span v-if="requestId" class="req-id">请求追踪 ID：{{ requestId }}</span>
            <el-button size="small" type="primary" plain @click="emit('retry')">
              重新加载
            </el-button>
          </div>
        </template>
      </el-alert>
    </div>

    <div v-else-if="empty" class="state-empty">
      <el-empty :description="emptyText || '暂无相关数据'" />
    </div>

    <slot v-else />
  </div>
</template>

<style scoped>
.async-state-box {
  width: 100%;
}
.state-loading,
.state-empty {
  padding: 24px 0;
}
.state-error {
  margin: 12px 0;
}
.error-extra {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.req-id {
  font-size: 12px;
  color: #64748b;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
</style>
