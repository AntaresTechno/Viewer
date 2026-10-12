<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { MiuixButton, MiuixCard, MiuixProgressIndicator, MiuixText } from "miuix-vue";
import { RouterLink } from "vue-router";
import { api, errMsg } from "@/api/client";
import type { DashboardSummary, JsEngines } from "@/api/client";
import { useAuth } from "@/stores/auth";
import { useRequestGate } from "@/composables/useRequestGate";
import { formatDateTime } from "@/utils/dateTime";

const auth = useAuth();
const gate = useRequestGate();
const data = ref<DashboardSummary | null>(null);
const loading = ref(true);
const error = ref("");

// ---- QuickJS 状态 ----
const js = ref<JsEngines | null>(null);

async function load() {
  const current = gate.start();
  loading.value = true;
  error.value = "";
  try {
    const [summary, engines] = await Promise.all([
      api.dashboard(),
      auth.can("js.read") ? api.jsEngines().catch(() => null) : Promise.resolve(null),
    ]);
    if (!current()) return;
    data.value = summary;
    js.value = engines;
  } catch (e) {
    if (current()) error.value = errMsg(e);
  } finally {
    if (current()) loading.value = false;
  }
}
onMounted(load);

const cards = [
  ["users_total", "用户", "/admin/users", "users.read"],
  ["sources_total", "书源", "/admin/sources", "books.sources.manage"],
  ["rss_sources_total", "订阅源", "/admin/rss-sources", "rss.manage"],
  ["media_sources_total", "媒体源", "/admin/media-sources", "media.sources.manage"],
  ["shelf_total", "书架条目", "/shelf", "books.shelf.read"],
  ["roles_total", "权限组", "/admin/roles", "roles.read"],
] as const;
const visibleCards = computed(() =>
  cards.filter(
    ([, , to]) =>
      (to !== "/admin/rss-sources" && to !== "/admin/media-sources") ||
      auth.can(to === "/admin/rss-sources" ? "rss.manage" : "media.sources.manage"),
  ),
);
</script>

<template>
  <section class="admin-page">
    <div class="page-head"
      ><div
        ><h2 class="page-title">管理概览</h2
        ><p class="page-sub">账号、内容来源与系统组件的运行概况</p></div
      ><MiuixButton :disabled="loading" @click="load">{{
        loading ? "刷新中…" : "刷新数据"
      }}</MiuixButton></div
    >
    <div v-if="error" class="feedback error" role="alert"
      >{{ error }} <button class="linkbtn" @click="load">重试</button></div
    >
    <div v-if="loading && !data" class="center" role="status"><MiuixProgressIndicator /></div>
    <template v-if="data">
      <div class="stat-grid">
        <component
          :is="auth.can(permission) ? RouterLink : 'div'"
          v-for="[k, label, to, permission] in visibleCards"
          :key="k"
          :to="auth.can(permission) ? to : undefined"
          class="stat-link"
        >
          <MiuixCard class="stat" :show-indication="false">
            <MiuixText type="title1">{{ data[k] }}</MiuixText>
            <div class="stat-label">{{ label }}</div>
          </MiuixCard>
        </component>
        <component
          :is="auth.isSuperuser ? RouterLink : 'div'"
          :to="auth.isSuperuser ? '/admin/plugins' : undefined"
          class="stat-link component-stat"
        >
          <MiuixCard class="stat" :show-indication="false">
            <MiuixText type="title1">
              {{ data.plugins_total + data.rule_engines_total + data.core_modules_total }}
            </MiuixText>
            <div class="stat-label">组件</div>
            <div class="component-breakdown">
              <span
                >插件 <b>{{ data.plugins_enabled }}/{{ data.plugins_total }}</b></span
              >
              <span
                >规则引擎 <b>{{ data.rule_engines_enabled }}/{{ data.rule_engines_total }}</b></span
              >
              <span
                >核心模块 <b>{{ data.core_modules_total }}</b></span
              >
            </div>
          </MiuixCard>
        </component>
      </div>
      <p class="muted"
        >启用账号 {{ data.users_active ?? 0 }} · 停用账号
        {{ data.users_total - (data.users_active ?? data.users_total) }} · 启用的超级管理员
        {{ data.superusers_active ?? 0 }} · 更新于 {{ formatDateTime(data.server_time) }}</p
      >

      <MiuixCard v-if="auth.can('users.read')" class="recent" :show-indication="false">
        <h3>最近注册</h3>
        <div class="table-scroll">
          <table class="md-table">
            <thead>
              <tr><th>ID</th><th>用户名</th><th>昵称</th><th>注册时间</th></tr>
            </thead>
            <tbody>
              <tr v-for="u in data.recent_users" :key="u.id">
                <td>{{ u.id }}</td>
                <td>{{ u.username }}</td>
                <td>{{ u.display_name }}</td>
                <td>{{ formatDateTime(u.created_at) }}</td>
              </tr>
            </tbody>
          </table>
          <div v-if="!data.recent_users.length" class="admin-empty">暂无注册记录</div>
        </div>
      </MiuixCard>

      <!-- QuickJS -->
      <MiuixCard v-if="auth.can('js.read')" class="recent" :show-indication="false">
        <h3>QuickJS</h3>
        <p class="js-desc"> 来源规则的脚本执行引擎。状态不可用时，可检查组件的安装与启用状态。 </p>
        <div v-if="js" class="js-row">
          <span class="engine-name">QuickJS</span>
          <span class="engine-state" :class="{ ready: js.current === 'quickjs' }">
            {{ js.current === "quickjs" ? "已安装并启用" : "未安装" }}
          </span>
        </div>
        <div v-else class="js-desc">暂时无法获取引擎状态，可刷新重试。</div>
      </MiuixCard>

      <p v-if="auth.isSuperuser" class="tip">
        提示：插件启停、书源、订阅源和媒体源管理均在「管理」分区。
      </p>
    </template>
  </section>
</template>

<style scoped>
.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 14px;
}
.stat {
  --app-card-pad: 22px;
}
.stat-link {
  min-width: 0;
  color: var(--app-color-text);
}
.stat-label {
  color: var(--m-color-on-surface-secondary);
  font-size: 13px;
  margin-top: 6px;
}
.component-stat {
  grid-column: span 2;
}
.component-breakdown {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-top: 12px;
}
.component-breakdown span {
  padding: 7px 8px;
  border-radius: 10px;
  background: var(--m-color-surface-container-high);
  color: var(--m-color-on-surface-secondary);
  font-size: 11px;
  white-space: nowrap;
}
.component-breakdown b {
  display: block;
  margin-top: 2px;
  color: var(--m-color-on-surface);
  font-size: 13px;
}
.recent {
  --app-card-pad: 22px;
  margin-top: 20px;
}
.recent h3 {
  margin: 0 0 10px;
}
.tip {
  color: var(--m-color-on-background-variant);
  font-size: 13px;
}
.js-desc {
  color: var(--m-color-on-surface-secondary);
  font-size: 13px;
  margin: 0 0 12px;
}
.js-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.engine-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--m-color-on-surface);
}
.engine-state {
  padding: 4px 9px;
  border-radius: 999px;
  background: var(--m-color-error-container);
  color: var(--m-color-on-error-container);
  font-size: 12px;
}
.engine-state.ready {
  background: var(--m-color-primary-container);
  color: var(--m-color-on-primary-container);
}
@media (max-width: 520px) {
  .stat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }
  .stat {
    --app-card-pad: 18px;
  }
  .component-stat {
    grid-column: 1 / -1;
  }
}
</style>
