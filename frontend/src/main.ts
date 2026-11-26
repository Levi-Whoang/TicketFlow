import { createApp } from "vue";
import { createPinia } from "pinia";
import ElementPlus from "element-plus";
import "element-plus/dist/index.css";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as ElementPlusIconsVue from "@element-plus/icons-vue";
import App from "./App.vue";
import router from "./router";
import { registerUnauthorizedHandler } from "./api/client";
import { useAuthStore } from "./stores/auth";
import "./styles/main.css";

const app = createApp(App);
const pinia = createPinia();

app.use(pinia);
app.use(router);
app.use(ElementPlus, { locale: zhCn });

for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component);
}

registerUnauthorizedHandler(() => {
  const auth = useAuthStore(pinia);
  auth.clearSession();
  if (router.currentRoute.value.path !== "/login") {
    void router.push({ path: "/login", query: { expired: "1" } });
  }
});

app.mount("#app");
