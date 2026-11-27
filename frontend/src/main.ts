import { createApp } from "vue";
import { createPinia } from "pinia";
import ElementPlus from "element-plus";
import "element-plus/dist/index.css";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import {
  Bell,
  Collection,
  DataAnalysis,
  DocumentAdd,
  List,
  Lock,
  Management,
  Plus,
  Tickets,
  Tools,
  UserFilled,
} from "@element-plus/icons-vue";
import App from "./App.vue";
import router from "./router";
import { registerForbiddenHandler, registerUnauthorizedHandler } from "./api/client";
import { useAuthStore } from "./stores/auth";
import "./styles/main.css";

const app = createApp(App);
const pinia = createPinia();

app.use(pinia);
app.use(router);
app.use(ElementPlus, { locale: zhCn });

const USED_ICONS = {
  Bell,
  Collection,
  DataAnalysis,
  DocumentAdd,
  List,
  Lock,
  Management,
  Plus,
  Tickets,
  Tools,
  UserFilled,
};
for (const [key, component] of Object.entries(USED_ICONS)) {
  app.component(key, component);
}

registerUnauthorizedHandler(() => {
  const auth = useAuthStore(pinia);
  auth.clearSession();
  if (router.currentRoute.value.path !== "/login") {
    void router.push({ path: "/login", query: { expired: "1" } });
  }
});

registerForbiddenHandler(() => {
  const auth = useAuthStore(pinia);
  void auth.refreshMe().catch(() => {
    // 刷新角色失败不阻断当前提示
  });
});

app.mount("#app");
