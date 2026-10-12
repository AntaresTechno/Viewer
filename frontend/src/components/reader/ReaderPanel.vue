<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from "vue";
import ReaderIcon from "./ReaderIcon.vue";
import type { ReadingTheme } from "@/utils/reading";
const props = defineProps<{
  open: boolean;
  instant?: boolean;
  title: string;
  subtitle?: string;
  theme?: ReadingTheme;
}>();
const emit = defineEmits<{ close: [] }>();
const panel = ref<HTMLElement | null>(null);
const leaving = ref(false);
let previous: HTMLElement | null = null;
let focusGeneration = 0;
function restoreFocus() {
  if (previous?.isConnected) previous.focus({ preventScroll: true });
}
function keys(event: KeyboardEvent) {
  if (event.key === "Escape") {
    event.stopPropagation();
    emit("close");
  }
  if (event.key !== "Tab") return;
  const targets = Array.from(
    panel.value?.querySelectorAll<HTMLElement>(
      'button:not(:disabled), input, select, textarea, a[href], [tabindex="0"]',
    ) || [],
  ).filter((el) => !el.hidden);
  if (!targets.length) {
    event.preventDefault();
    panel.value?.focus();
    return;
  }
  const first = targets[0],
    last = targets[targets.length - 1];
  if (
    event.shiftKey &&
    (document.activeElement === first || document.activeElement === panel.value)
  ) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}
watch(
  () => props.open,
  async (open) => {
    const request = ++focusGeneration;
    if (!open) {
      leaving.value = !!panel.value;
      restoreFocus();
      return;
    }
    previous = document.activeElement as HTMLElement | null;
    await nextTick();
    if (request !== focusGeneration || !props.open) return;
    (
      panel.value?.querySelector<HTMLElement>('input:not([type="range"]):not([type="checkbox"])') ||
      panel.value?.querySelector<HTMLElement>("button") ||
      panel.value
    )?.focus({ preventScroll: true });
  },
  { immediate: true },
);
onBeforeUnmount(() => {
  ++focusGeneration;
  if (props.open) restoreFocus();
});
</script>
<template>
  <Teleport to="body"
    ><Transition name="reader-drawer" :css="!instant" @after-leave="leaving = false"
      ><div
        v-show="open"
        class="reading-surface reader-overlay"
        :data-theme="theme || 'paper'"
        :data-reader-motion="instant ? 'instant' : undefined"
        :inert="!open"
        :aria-hidden="!open || undefined"
        @click.self="emit('close')"
        @keydown="keys"
      >
        <aside
          v-if="open || leaving"
          ref="panel"
          class="reader-panel"
          role="dialog"
          aria-modal="true"
          :aria-label="title"
          tabindex="-1"
        >
          <header class="reader-panel-head"
            ><div
              ><h2>{{ title }}</h2
              ><p v-if="subtitle">{{ subtitle }}</p></div
            ><button class="reading-icon" aria-label="关闭面板" @click="emit('close')"
              ><ReaderIcon name="close" /></button
          ></header>
          <div class="reader-panel-body"><slot /></div
          ><footer v-if="$slots.footer" class="reader-panel-footer"><slot name="footer" /></footer>
        </aside> </div></Transition
  ></Teleport>
</template>
