<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { api } from "@/api/client";
import type { RuleVerification } from "@/api/client";
import { useAuth } from "@/stores/auth";
import { enableRuleInteraction, pendingRuleRequests } from "@/services/ruleInteraction";
import WebViewDialog from "./WebViewDialog.vue";

const auth = useAuth();
const allowed = computed(
  () => auth.isLoggedIn && auth.can("webview.use") && auth.can("legado.login"),
);
const active = ref<RuleVerification>();
let timer: ReturnType<typeof setTimeout> | undefined;
let generation = 0;

async function poll(run: number) {
  let delay = 1000;
  try {
    const result = await api.verificationPending();
    if (run !== generation) return;
    active.value = result.items.find((item) => item.id === active.value?.id) || result.items[0];
  } catch (e) {
    const status = (e as { response?: { status?: number } })?.response?.status;
    if (run === generation && (status === 401 || status === 403 || status === 404))
      active.value = undefined;
    // Preserve entered text on a transient failure and back off unavailable APIs.
    delay = 5000;
  }
  if (run === generation) timer = setTimeout(() => void poll(run), delay);
}

watch(
  allowed,
  (value) => {
    enableRuleInteraction(value);
    if (!value) active.value = undefined;
  },
  { immediate: true },
);

watch(
  () => allowed.value && (pendingRuleRequests.value > 0 || !!active.value),
  (running) => {
    const run = ++generation;
    clearTimeout(timer);
    if (running) void poll(run);
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  generation++;
  clearTimeout(timer);
  enableRuleInteraction(false);
});
</script>

<template>
  <WebViewDialog
    v-if="active"
    :key="active.id"
    :model-value="true"
    :source-url="active.sourceUrl"
    :verification="active"
    @update:model-value="active = undefined"
  />
</template>
