<script setup lang="ts">
import { watch } from "vue";
import { useRouter } from "vue-router";
import { pluginCapabilities, routePluginAvailable } from "@/services/pluginAvailability";
import AppDialogHost from "@/components/AppDialogHost.vue";
import RuleVerificationHost from "@/components/RuleVerificationHost.vue";
const router = useRouter();
let redirecting = false;
watch(pluginCapabilities, () => {
  const route = router.currentRoute.value;
  if (!redirecting && !routePluginAvailable(route.meta, route.params.name)) {
    redirecting = true;
    void router.replace(route.meta.pluginUi ? "/admin/plugins" : "/shelf").finally(() => {
      redirecting = false;
    });
  }
});
</script>

<template>
  <RuleVerificationHost />
  <router-view v-slot="{ Component, route }"
    ><component
      :is="Component"
      :key="
        route.path === '/reader'
          ? `${route.path}:${route.query.id || route.query.book || ''}`
          : undefined
      "
  /></router-view>
  <AppDialogHost />
</template>
