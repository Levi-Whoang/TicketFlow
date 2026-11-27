import { computed, ref } from "vue";
import { defineStore } from "pinia";
import { authApi } from "@/api/endpoints";
import { MUST_CHANGE_PASSWORD_KEY, TOKEN_STORAGE_KEY } from "@/api/client";
import type { RoleCode, UserInfo } from "@/api/types";
import { useNotificationStore } from "@/stores/notifications";

export const useAuthStore = defineStore("auth", () => {
  const token = ref<string | null>(localStorage.getItem(TOKEN_STORAGE_KEY));
  const mustChangePassword = ref<boolean>(
    localStorage.getItem(MUST_CHANGE_PASSWORD_KEY) === "true",
  );
  const user = ref<UserInfo | null>(null);
  const initialized = ref<boolean>(false);

  const isAuthenticated = computed(() => Boolean(token.value));
  const roles = computed<RoleCode[]>(() => user.value?.roles ?? []);
  const isAdmin = computed(() => roles.value.includes("admin"));
  const isTechnician = computed(() => roles.value.includes("technician"));
  const isEmployee = computed(() => roles.value.includes("employee"));

  const defaultHomePath = computed(() => {
    if (mustChangePassword.value) return "/change-password";
    if (isAdmin.value) return "/admin/statistics";
    if (isTechnician.value) return "/tech/workbench";
    return "/tickets";
  });

  function hasAnyRole(allowed?: RoleCode[]): boolean {
    if (!allowed || allowed.length === 0) return true;
    return allowed.some((r) => roles.value.includes(r));
  }

  function setSession(accessToken: string, requirePasswordChange: boolean): void {
    token.value = accessToken;
    mustChangePassword.value = requirePasswordChange;
    localStorage.setItem(TOKEN_STORAGE_KEY, accessToken);
    localStorage.setItem(MUST_CHANGE_PASSWORD_KEY, String(requirePasswordChange));
  }

  function clearSession(): void {
    token.value = null;
    mustChangePassword.value = false;
    user.value = null;
    initialized.value = true;
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    localStorage.removeItem(MUST_CHANGE_PASSWORD_KEY);
    useNotificationStore().reset();
  }

  async function login(identifier: string, password: string): Promise<void> {
    const res = await authApi.login(identifier, password);
    setSession(res.access_token, res.must_change_password);
    if (res.must_change_password) {
      user.value = null;
      initialized.value = true;
      return;
    }
    user.value = await authApi.me();
    initialized.value = true;
  }

  async function bootstrap(): Promise<void> {
    if (initialized.value) return;
    if (!token.value) {
      initialized.value = true;
      return;
    }
    if (mustChangePassword.value) {
      initialized.value = true;
      return;
    }
    try {
      user.value = await authApi.me();
      initialized.value = true;
    } catch {
      clearSession();
    }
  }

  async function refreshMe(): Promise<void> {
    if (!token.value || mustChangePassword.value) return;
    user.value = await authApi.me();
  }

  return {
    token,
    mustChangePassword,
    user,
    initialized,
    isAuthenticated,
    roles,
    isAdmin,
    isTechnician,
    isEmployee,
    defaultHomePath,
    hasAnyRole,
    setSession,
    clearSession,
    login,
    bootstrap,
    refreshMe,
  };
});
