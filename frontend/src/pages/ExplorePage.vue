<script setup lang="ts">
import { computed, defineAsyncComponent } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useAuth } from "@/stores/auth";

const BookDiscover = defineAsyncComponent(() => import("@/components/discover/BookDiscover.vue"));
const MediaDiscover = defineAsyncComponent(() => import("@/pages/media/MediaDiscoverPage.vue"));
const auth = useAuth();
const route = useRoute();
const router = useRouter();
const tabs = computed(() => [
  ...(auth.can("books.explore") ? [{ key: "books", label: "书籍" }] : []),
  ...(auth.can("media.sources.read") ? [{ key: "media", label: "媒体" }] : []),
]);
const selected = computed(
  () => tabs.value.find((tab) => tab.key === route.query.tab)?.key ?? tabs.value[0]?.key,
);
const component = computed(() => (selected.value === "media" ? MediaDiscover : BookDiscover));

function selectTab(tab: string) {
  void router.replace({ path: "/explore", query: { ...route.query, tab } });
}
</script>

<template>
  <div class="discover-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">发现</h2>
        <p class="page-sub">探索书籍、漫画、音频与视频</p>
      </div>
    </div>
    <nav v-if="tabs.length" class="discover-tabs" aria-label="发现内容类型">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        :aria-pressed="selected === tab.key"
        :class="{ selected: selected === tab.key }"
        @click="selectTab(tab.key)"
        >{{ tab.label }}</button
      >
    </nav>
    <KeepAlive v-if="selected">
      <component :is="component" :embedded="true" />
    </KeepAlive>
    <p v-else class="empty">暂无发现权限，请联系管理员开启书籍或媒体浏览权限。</p>
  </div>
</template>

<style scoped>
.discover-tabs {
  display: flex;
  gap: 4px;
  padding: 4px;
  margin: 4px 0 18px;
  width: fit-content;
  border-radius: var(--app-shape-full, 999px);
  background: var(--app-segment-track);
}
.discover-tabs button {
  padding: 8px 28px;
  border: 0;
  border-radius: inherit;
  cursor: pointer;
  background: transparent;
  color: var(--app-color-text-muted);
  font: inherit;
  font-size: 14px;
}
.discover-tabs button.selected {
  background: var(--app-segment-thumb);
  color: var(--app-segment-thumb-foreground);
  font-weight: 600;
}
.discover-tabs button:focus-visible {
  outline: 2px solid var(--app-color-primary);
  outline-offset: 2px;
}
</style>
