<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import AsyncStateBox from "@/components/AsyncStateBox.vue";
import { extractErrorMessage, extractRequestId } from "@/api/client";
import { ticketsApi, usersApi } from "@/api/endpoints";
import type {
  CommentItem,
  CommentVisibility,
  TicketDetail,
  TicketHistoryItem,
  TicketPriority,
  TicketStatus,
  TicketType,
  UserInfo,
} from "@/api/types";
import { useAuthStore } from "@/stores/auth";
import { useNotificationStore } from "@/stores/notifications";
import { formatLocalTime, PRIORITY_META, STATUS_META, TYPE_LABELS } from "@/utils/format";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const notificationStore = useNotificationStore();

const ticketId = computed(() => Number(route.params.id));

const loading = ref(false);
const error = ref<string | null>(null);
const requestId = ref<string | null>(null);
const ticket = ref<TicketDetail | null>(null);
const comments = ref<CommentItem[]>([]);
const history = ref<TicketHistoryItem[]>([]);
const technicians = ref<UserInfo[]>([]);

const actionBusy = ref(false);
const commentContent = ref("");
const commentVisibility = ref<CommentVisibility>("public");
const commentSubmitting = ref(false);

// 编辑工单对话框
const editVisible = ref(false);
const editForm = reactive<{
  title: string;
  description: string;
  ticket_type: TicketType;
  priority: TicketPriority;
}>({
  title: "",
  description: "",
  ticket_type: "fault",
  priority: "medium",
});

// 分配/转派对话框
const assignDialogVisible = ref(false);
const assignMode = ref<"assign" | "transfer">("assign");
const assignForm = reactive({
  assigneeId: null as number | null,
  reason: "",
});

// 调整优先级对话框
const priorityVisible = ref(false);
const priorityForm = reactive<{ priority: TicketPriority; reason: string }>({
  priority: "medium",
  reason: "",
});

// 通用原因/解决说明对话框（取消、拒绝、解决、重开、软删除）
type ReasonAction = "cancel" | "reject" | "resolve" | "reopen" | "softDelete";
const reasonDialogVisible = ref(false);
const reasonAction = ref<ReasonAction>("resolve");
const reasonText = ref("");

const isSubmitter = computed(
  () => Boolean(ticket.value && auth.user && ticket.value.submitted_by.id === auth.user.id),
);
const isCurrentAssignee = computed(
  () =>
    Boolean(
      ticket.value &&
        auth.user &&
        auth.isTechnician &&
        ticket.value.assignee?.id === auth.user.id,
    ),
);
const isActiveStatus = computed(() =>
  Boolean(
    ticket.value &&
      ["pending_acceptance", "assigned", "in_progress", "pending_confirmation"].includes(
        ticket.value.status,
      ),
  ),
);

const canEdit = computed(
  () =>
    Boolean(
      ticket.value &&
        isSubmitter.value &&
        ticket.value.status === "pending_acceptance" &&
        !ticket.value.assignee,
    ),
);
const canCancel = computed(() => canEdit.value);
const canClaim = computed(
  () =>
    Boolean(
      ticket.value &&
        auth.isTechnician &&
        ticket.value.status === "pending_acceptance" &&
        !ticket.value.assignee,
    ),
);
const canAssign = computed(
  () =>
    Boolean(
      ticket.value &&
        auth.isAdmin &&
        ticket.value.status === "pending_acceptance" &&
        !ticket.value.assignee,
    ),
);
const canTransfer = computed(
  () =>
    Boolean(
      ticket.value &&
        auth.isAdmin &&
        ["assigned", "in_progress"].includes(ticket.value.status) &&
        ticket.value.assignee,
    ),
);
const canReject = computed(() => canAssign.value);
const canAdjustPriority = computed(() => Boolean(auth.isAdmin && isActiveStatus.value));
const canStart = computed(
  () => Boolean(ticket.value && isCurrentAssignee.value && ticket.value.status === "assigned"),
);
const canResolve = computed(
  () => Boolean(ticket.value && isCurrentAssignee.value && ticket.value.status === "in_progress"),
);
const canCloseOrReopen = computed(
  () =>
    Boolean(
      ticket.value && isSubmitter.value && ticket.value.status === "pending_confirmation",
    ),
);
const canAddInternalNote = computed(() =>
  Boolean(
    ticket.value &&
      ["assigned", "in_progress", "pending_confirmation"].includes(ticket.value.status) &&
      ticket.value.assignee &&
      (auth.isAdmin || isCurrentAssignee.value),
  ),
);
const canPostPublicComment = computed(() => {
  if (!ticket.value || !isActiveStatus.value) return false;
  return isSubmitter.value || isCurrentAssignee.value || auth.isAdmin;
});
const assignableTechnicians = computed(() => {
  if (assignMode.value === "transfer" && ticket.value?.assignee) {
    const currentId = ticket.value.assignee.id;
    return technicians.value.filter((tech) => tech.id !== currentId);
  }
  return technicians.value;
});

function handleGoBack(): void {
  if (window.history.length > 1) {
    router.back();
  } else {
    void router.push(auth.defaultHomePath);
  }
}

const reasonDialogTitle = computed(() => {
  const titles: Record<ReasonAction, string> = {
    cancel: "取消工单",
    reject: "拒绝工单",
    resolve: "标记已解决",
    reopen: "重新打开工单",
    softDelete: "软删除异常工单",
  };
  return titles[reasonAction.value];
});

const reasonRequired = computed(() => reasonAction.value !== "cancel");

async function loadTechnicians(): Promise<void> {
  if (!auth.isAdmin) return;
  try {
    const res = await usersApi.list(1, 100);
    technicians.value = res.items.filter(
      (u) => u.is_active && u.roles.includes("technician"),
    );
  } catch {
    // 非关键下拉失败不阻断工单详情
  }
}

async function loadAll(): Promise<void> {
  if (!Number.isFinite(ticketId.value) || ticketId.value <= 0) {
    error.value = "无效的工单编号";
    return;
  }
  loading.value = true;
  error.value = null;
  requestId.value = null;
  try {
    const [detail, commentRes, historyRes] = await Promise.all([
      ticketsApi.detail(ticketId.value),
      ticketsApi.listComments(ticketId.value, 1, 100),
      ticketsApi.listHistory(ticketId.value, 1, 100),
    ]);
    ticket.value = detail;
    comments.value = commentRes.items;
    history.value = historyRes.items;
    void notificationStore.refreshUnreadCount();
  } catch (err) {
    error.value = extractErrorMessage(err);
    requestId.value = extractRequestId(err);
  } finally {
    loading.value = false;
  }
}

function openEditDialog(): void {
  if (!ticket.value) return;
  editForm.title = ticket.value.title;
  editForm.description = ticket.value.description;
  editForm.ticket_type = ticket.value.ticket_type;
  editForm.priority = ticket.value.priority;
  editVisible.value = true;
}

async function submitEdit(): Promise<void> {
  if (!ticket.value) return;
  actionBusy.value = true;
  try {
    await ticketsApi.update(ticket.value.id, {
      title: editForm.title.trim(),
      description: editForm.description.trim(),
      ticket_type: editForm.ticket_type,
      priority: editForm.priority,
    });
    editVisible.value = false;
    ElMessage.success("工单内容已更新");
    await loadAll();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    actionBusy.value = false;
  }
}

function openAssignDialog(mode: "assign" | "transfer"): void {
  assignMode.value = mode;
  assignForm.assigneeId = null;
  assignForm.reason = "";
  assignDialogVisible.value = true;
  if (technicians.value.length === 0) {
    void loadTechnicians();
  }
}

async function submitAssign(): Promise<void> {
  if (!ticket.value || !assignForm.assigneeId) {
    ElMessage.warning("请选择目标技术人员");
    return;
  }
  actionBusy.value = true;
  try {
    if (assignMode.value === "assign") {
      await ticketsApi.assign(ticket.value.id, assignForm.assigneeId, assignForm.reason.trim());
      ElMessage.success("工单分配成功");
    } else {
      await ticketsApi.transfer(ticket.value.id, assignForm.assigneeId, assignForm.reason.trim());
      ElMessage.success("工单转派成功");
    }
    assignDialogVisible.value = false;
    await loadAll();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    actionBusy.value = false;
  }
}

function openPriorityDialog(): void {
  if (!ticket.value) return;
  priorityForm.priority = ticket.value.priority;
  priorityForm.reason = "";
  priorityVisible.value = true;
}

async function submitPriority(): Promise<void> {
  if (!ticket.value || !priorityForm.reason.trim()) {
    ElMessage.warning("请填写调整优先级原因");
    return;
  }
  actionBusy.value = true;
  try {
    await ticketsApi.adjustPriority(
      ticket.value.id,
      priorityForm.priority,
      priorityForm.reason.trim(),
    );
    priorityVisible.value = false;
    ElMessage.success("优先级已更新");
    await loadAll();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    actionBusy.value = false;
  }
}

function openReasonDialog(action: ReasonAction): void {
  reasonAction.value = action;
  reasonText.value = "";
  reasonDialogVisible.value = true;
}

async function submitReasonAction(): Promise<void> {
  if (!ticket.value) return;
  const trimmed = reasonText.value.trim();
  if (reasonRequired.value && !trimmed) {
    ElMessage.warning("请填写必填说明或原因");
    return;
  }
  actionBusy.value = true;
  try {
    if (reasonAction.value === "cancel") {
      await ticketsApi.cancel(ticket.value.id, trimmed || undefined);
      ElMessage.success("工单已取消");
    } else if (reasonAction.value === "reject") {
      await ticketsApi.reject(ticket.value.id, trimmed);
      ElMessage.success("工单已拒绝");
    } else if (reasonAction.value === "resolve") {
      await ticketsApi.resolve(ticket.value.id, trimmed);
      ElMessage.success("已标记为待确认");
    } else if (reasonAction.value === "reopen") {
      await ticketsApi.reopen(ticket.value.id, trimmed);
      ElMessage.success("工单已重新打开，退回技术员处理中");
    } else if (reasonAction.value === "softDelete") {
      await ticketsApi.softDelete(ticket.value.id, trimmed);
      reasonDialogVisible.value = false;
      ElMessage.success("工单已软删除归档");
      await router.replace("/admin/tickets");
      return;
    }
    reasonDialogVisible.value = false;
    await loadAll();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    actionBusy.value = false;
  }
}

async function handleClaim(): Promise<void> {
  if (!ticket.value) return;
  actionBusy.value = true;
  try {
    await ticketsApi.claim(ticket.value.id);
    ElMessage.success("领取成功，已分配给您");
    await loadAll();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
    await loadAll();
  } finally {
    actionBusy.value = false;
  }
}

async function handleStart(): Promise<void> {
  if (!ticket.value) return;
  actionBusy.value = true;
  try {
    await ticketsApi.start(ticket.value.id);
    ElMessage.success("已开始处理该工单");
    await loadAll();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    actionBusy.value = false;
  }
}

async function handleCloseConfirm(): Promise<void> {
  if (!ticket.value) return;
  try {
    const { value } = await ElMessageBox.prompt(
      "确认该工单问题已解决并关闭？关闭后无法重新打开。",
      "确认关闭工单",
      {
        confirmButtonText: "确认关闭",
        cancelButtonText: "取消",
        inputPlaceholder: "可选：填写关闭备注",
      },
    );
    actionBusy.value = true;
    await ticketsApi.close(ticket.value.id, value?.trim() || undefined);
    ElMessage.success("工单已确认关闭");
    await loadAll();
  } catch (err) {
    if (err !== "cancel" && err !== "close") {
      ElMessage.error(extractErrorMessage(err));
    }
  } finally {
    actionBusy.value = false;
  }
}

async function submitComment(): Promise<void> {
  if (!ticket.value || !commentContent.value.trim()) {
    ElMessage.warning("请输入评论内容");
    return;
  }
  commentSubmitting.value = true;
  try {
    const visibility: CommentVisibility = canAddInternalNote.value
      ? commentVisibility.value
      : "public";
    await ticketsApi.addComment(ticket.value.id, commentContent.value.trim(), visibility);
    commentContent.value = "";
    ElMessage.success(visibility === "internal" ? "内部备注已添加" : "公开回复已发送");
    await loadAll();
  } catch (err) {
    ElMessage.error(extractErrorMessage(err));
  } finally {
    commentSubmitting.value = false;
  }
}

watch(ticketId, () => {
  void loadAll();
});

onMounted(() => {
  void loadAll();
  void loadTechnicians();
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h2 class="page-title">
          工单详情 <span v-if="ticket" class="mono-text">#{{ ticket.id }}</span>
        </h2>
      </div>
      <el-button @click="handleGoBack">返回上一页</el-button>
    </div>

    <AsyncStateBox :loading="loading" :error="error" :request-id="requestId" @retry="loadAll">
      <template v-if="ticket">
        <el-card class="mb-16">
          <div class="detail-top">
            <div>
              <h3 class="ticket-title">{{ ticket.title }}</h3>
              <div class="tag-row">
                <el-tag :type="STATUS_META[ticket.status].tagType">
                  {{ STATUS_META[ticket.status].label }}
                </el-tag>
                <el-tag :type="PRIORITY_META[ticket.priority].tagType" effect="plain">
                  优先级：{{ PRIORITY_META[ticket.priority].label }}
                </el-tag>
                <el-tag type="info" effect="plain">
                  {{ TYPE_LABELS[ticket.ticket_type] }}
                </el-tag>
              </div>
            </div>

            <div class="action-bar">
              <el-button v-if="canEdit" :disabled="actionBusy" @click="openEditDialog">
                编辑工单
              </el-button>
              <el-button
                v-if="canCancel"
                type="info"
                plain
                :disabled="actionBusy"
                @click="openReasonDialog('cancel')"
              >
                取消工单
              </el-button>
              <el-button
                v-if="canClaim"
                type="primary"
                :loading="actionBusy"
                @click="handleClaim"
              >
                主动领取
              </el-button>
              <el-button
                v-if="canAssign"
                type="primary"
                :disabled="actionBusy"
                @click="openAssignDialog('assign')"
              >
                分配处理人
              </el-button>
              <el-button
                v-if="canTransfer"
                type="warning"
                plain
                :disabled="actionBusy"
                @click="openAssignDialog('transfer')"
              >
                转派处理人
              </el-button>
              <el-button
                v-if="canStart"
                type="primary"
                :loading="actionBusy"
                @click="handleStart"
              >
                开始处理
              </el-button>
              <el-button
                v-if="canResolve"
                type="success"
                :disabled="actionBusy"
                @click="openReasonDialog('resolve')"
              >
                标记已解决
              </el-button>
              <el-button
                v-if="canCloseOrReopen"
                type="success"
                :disabled="actionBusy"
                @click="handleCloseConfirm"
              >
                确认关闭
              </el-button>
              <el-button
                v-if="canCloseOrReopen"
                type="warning"
                :disabled="actionBusy"
                @click="openReasonDialog('reopen')"
              >
                重新打开
              </el-button>
              <el-button
                v-if="canAdjustPriority"
                plain
                :disabled="actionBusy"
                @click="openPriorityDialog"
              >
                调整优先级
              </el-button>
              <el-button
                v-if="canReject"
                type="danger"
                plain
                :disabled="actionBusy"
                @click="openReasonDialog('reject')"
              >
                拒绝工单
              </el-button>
              <el-button
                v-if="auth.isAdmin"
                type="danger"
                link
                :disabled="actionBusy"
                @click="openReasonDialog('softDelete')"
              >
                软删除
              </el-button>
            </div>
          </div>

          <el-divider />

          <div class="description-box">{{ ticket.description }}</div>

          <el-descriptions :column="3" border class="mt-16" size="small">
            <el-descriptions-item label="提交人">{{
              ticket.submitted_by.username
            }}</el-descriptions-item>
            <el-descriptions-item label="当前处理人">{{
              ticket.assignee?.username || "未分配"
            }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">{{
              formatLocalTime(ticket.created_at)
            }}</el-descriptions-item>
            <el-descriptions-item label="分配时间">{{
              formatLocalTime(ticket.assigned_at)
            }}</el-descriptions-item>
            <el-descriptions-item label="首次公开响应">{{
              formatLocalTime(ticket.first_response_at)
            }}</el-descriptions-item>
            <el-descriptions-item label="首次解决时间">{{
              formatLocalTime(ticket.first_resolved_at)
            }}</el-descriptions-item>
            <el-descriptions-item v-if="ticket.sla" label="响应 SLA 截止">
              {{ formatLocalTime(ticket.sla.response_due_at) }}
            </el-descriptions-item>
            <el-descriptions-item v-if="ticket.sla" label="解决 SLA 截止">
              {{ formatLocalTime(ticket.sla.resolution_due_at) }}
            </el-descriptions-item>
            <el-descriptions-item label="关闭时间">{{
              formatLocalTime(ticket.closed_at)
            }}</el-descriptions-item>
          </el-descriptions>
        </el-card>

        <el-row :gutter="16">
          <el-col :xs="24" :lg="14">
            <el-card class="mb-16">
              <template #header>
                <span class="section-title">回复与处理备注（{{ comments.length }}）</span>
              </template>

              <div v-if="comments.length === 0" class="muted-empty">暂无评论记录</div>
              <div v-else class="comment-list">
                <div
                  v-for="item in comments"
                  :key="item.id"
                  class="comment-item"
                  :class="{ 'is-internal': item.visibility === 'internal' }"
                >
                  <div class="comment-meta">
                    <span class="comment-author">{{ item.author.username }}</span>
                    <el-tag
                      size="small"
                      :type="item.visibility === 'internal' ? 'warning' : 'success'"
                      effect="plain"
                    >
                      {{ item.visibility === "internal" ? "内部备注（员工不可见）" : "公开回复" }}
                    </el-tag>
                    <span class="comment-time">{{ formatLocalTime(item.created_at) }}</span>
                  </div>
                  <div class="comment-body">{{ item.content }}</div>
                </div>
              </div>

              <template v-if="canPostPublicComment || canAddInternalNote">
                <el-divider />
                <div class="comment-composer">
                  <div v-if="canAddInternalNote" class="mb-8">
                    <el-radio-group v-model="commentVisibility" size="small">
                      <el-radio-button value="public">公开回复（员工可见）</el-radio-button>
                      <el-radio-button value="internal">内部备注（仅处理人/管理员）</el-radio-button>
                    </el-radio-group>
                  </div>
                  <el-input
                    v-model="commentContent"
                    type="textarea"
                    :rows="3"
                    placeholder="输入回复或处理进展说明..."
                  />
                  <div class="composer-actions">
                    <el-button
                      type="primary"
                      :loading="commentSubmitting"
                      @click="submitComment"
                    >
                      发送{{ commentVisibility === "internal" && canAddInternalNote ? "内部备注" : "公开回复" }}
                    </el-button>
                  </div>
                </div>
              </template>
            </el-card>
          </el-col>

          <el-col :xs="24" :lg="10">
            <el-card>
              <template #header>
                <span class="section-title">状态流转时间线（{{ history.length }}）</span>
              </template>

              <el-timeline>
                <el-timeline-item
                  v-for="h in history"
                  :key="h.id"
                  :timestamp="formatLocalTime(h.created_at)"
                  placement="top"
                >
                  <div class="timeline-card">
                    <div>
                      <strong>{{ h.actor.username }}</strong>
                      <span v-if="h.from_status">
                        将状态从
                        <el-tag size="small" :type="STATUS_META[h.from_status as TicketStatus].tagType">
                          {{ STATUS_META[h.from_status as TicketStatus].label }}
                        </el-tag>
                        变更为
                      </span>
                      <span v-else> 创建工单，初始状态为 </span>
                      <el-tag size="small" :type="STATUS_META[h.to_status].tagType">
                        {{ STATUS_META[h.to_status].label }}
                      </el-tag>
                    </div>
                    <div v-if="h.reason" class="timeline-reason">说明：{{ h.reason }}</div>
                  </div>
                </el-timeline-item>
              </el-timeline>
            </el-card>
          </el-col>
        </el-row>
      </template>
    </AsyncStateBox>

    <!-- 编辑工单对话框 -->
    <el-dialog v-model="editVisible" title="编辑工单内容" width="540px">
      <el-form label-position="top">
        <el-form-item label="工单标题">
          <el-input v-model="editForm.title" maxlength="200" />
        </el-form-item>
        <el-form-item label="工单类型">
          <el-select v-model="editForm.ticket_type" style="width: 100%">
            <el-option label="故障报修" value="fault" />
            <el-option label="软件申请" value="software" />
            <el-option label="权限申请" value="permission" />
          </el-select>
        </el-form-item>
        <el-form-item label="建议优先级">
          <el-select v-model="editForm.priority" style="width: 100%">
            <el-option label="低" value="low" />
            <el-option label="中" value="medium" />
            <el-option label="高" value="high" />
            <el-option label="紧急" value="urgent" />
          </el-select>
        </el-form-item>
        <el-form-item label="详细描述">
          <el-input v-model="editForm.description" type="textarea" :rows="4" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="actionBusy" @click="submitEdit">保存修改</el-button>
      </template>
    </el-dialog>

    <!-- 分配/转派对话框 -->
    <el-dialog
      v-model="assignDialogVisible"
      :title="assignMode === 'assign' ? '分配工单给技术人员' : '转派工单处理人'"
      width="480px"
    >
      <el-form label-position="top">
        <el-form-item label="目标技术人员">
          <el-select
            v-model="assignForm.assigneeId"
            placeholder="请选择启用状态的技术人员"
            style="width: 100%"
          >
            <el-option
              v-for="tech in assignableTechnicians"
              :key="tech.id"
              :label="`${tech.username} (${tech.email})`"
              :value="tech.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="说明 / 原因（可选）">
          <el-input v-model="assignForm.reason" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="assignDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="actionBusy" @click="submitAssign">确认提交</el-button>
      </template>
    </el-dialog>

    <!-- 调整优先级对话框 -->
    <el-dialog v-model="priorityVisible" title="调整工单优先级" width="460px">
      <el-form label-position="top">
        <el-form-item label="新优先级">
          <el-select v-model="priorityForm.priority" style="width: 100%">
            <el-option label="低" value="low" />
            <el-option label="中" value="medium" />
            <el-option label="高" value="high" />
            <el-option label="紧急" value="urgent" />
          </el-select>
        </el-form-item>
        <el-form-item label="调整原因（必填，写入审计）">
          <el-input v-model="priorityForm.reason" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="priorityVisible = false">取消</el-button>
        <el-button type="primary" :loading="actionBusy" @click="submitPriority">确认调整</el-button>
      </template>
    </el-dialog>

    <!-- 通用原因/解决说明对话框 -->
    <el-dialog v-model="reasonDialogVisible" :title="reasonDialogTitle" width="480px">
      <el-form label-position="top">
        <el-form-item
          :label="
            reasonAction === 'resolve'
              ? '解决说明（必填）'
              : reasonRequired
                ? '操作原因（必填）'
                : '取消原因（可选）'
          "
        >
          <el-input v-model="reasonText" type="textarea" :rows="4" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reasonDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="actionBusy" @click="submitReasonAction">
          确认提交
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.mb-16 {
  margin-bottom: 16px;
}
.mb-8 {
  margin-bottom: 8px;
}
.mt-16 {
  margin-top: 16px;
}
.detail-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}
.ticket-title {
  margin: 0 0 10px;
  font-size: 19px;
}
.tag-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.action-bar {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.description-box {
  white-space: pre-wrap;
  line-height: 1.7;
  color: #334155;
  background: #f8fafc;
  padding: 14px 16px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
}
.section-title {
  font-weight: 600;
}
.muted-empty {
  color: #94a3b8;
  text-align: center;
  padding: 16px 0;
}
.comment-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.comment-item {
  padding: 12px 14px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
}
.comment-item.is-internal {
  background: #fffbeb;
  border-color: #fde68a;
}
.comment-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}
.comment-author {
  font-weight: 600;
}
.comment-time {
  margin-left: auto;
  font-size: 12px;
  color: #64748b;
}
.comment-body {
  white-space: pre-wrap;
  line-height: 1.6;
}
.composer-actions {
  margin-top: 10px;
  display: flex;
  justify-content: flex-end;
}
.timeline-reason {
  margin-top: 6px;
  color: #475569;
  font-size: 13px;
}
</style>
