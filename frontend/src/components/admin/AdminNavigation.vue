<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { useAuth } from "@/stores/auth";
import { adminNavigation } from "@/services/adminNavigation";
const auth = useAuth();
const route = useRoute();
const items = computed(() =>
  adminNavigation.filter(
    (item) => auth.can(item.permission) && (!("superuser" in item) || auth.isSuperuser),
  ),
);
</script>

<template>
  <nav class="admin-navigation" aria-label="管理员面板">
    <RouterLink
      v-for="item in items"
      :key="item.to"
      :to="item.to"
      :class="{
        selected: item.to === '/admin' ? route.path === item.to : route.path.startsWith(item.to),
      }"
      :aria-current="
        (item.to === '/admin' ? route.path === item.to : route.path.startsWith(item.to))
          ? 'page'
          : undefined
      "
    >
      {{ item.label }}
    </RouterLink>
  </nav>
</template>

<style scoped>
.admin-navigation {
  display: flex;
  gap: 4px;
  overflow-x: auto;
  padding: 5px;
  margin-bottom: 24px;
  border: 1px solid var(--app-color-divider);
  border-radius: var(--app-shape-lg);
  background: var(--app-color-surface-low);
}
a {
  flex-shrink: 0;
  padding: 10px 16px;
  border-radius: var(--app-shape-md);
  color: var(--app-color-text-muted);
  font-size: 13px;
  font-weight: 600;
}
a:hover {
  background: var(--app-color-surface-high);
  color: var(--app-color-text);
}
a.selected {
  background: var(--app-color-primary-container);
  color: var(--app-color-on-primary-container);
}
@media (max-width: 600px) {
  a {
    padding: 10px 12px;
  }
  .admin-navigation {
    margin-bottom: 18px;
  }
}
</style>
