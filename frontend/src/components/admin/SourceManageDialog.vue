<script setup lang="ts">
import { MiuixButton, MiuixDialog, MiuixSwitch } from "miuix-vue";

defineProps<{
  modelValue: boolean;
  sourceName: string | null;
  sourceUrl: string;
  enabled: boolean;
  busy?: boolean;
}>();

defineEmits<{
  "update:modelValue": [value: boolean];
  toggle: [];
}>();
</script>

<template>
  <MiuixDialog
    :model-value="modelValue"
    title="管理源"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <div class="manage-body">
      <div class="source-info">
        <p class="source-name">{{ sourceName || "（未命名）" }}</p>
        <code class="source-url">{{ sourceUrl }}</code>
      </div>
      <div class="enabled-row">
        <span>启用源</span>
        <MiuixSwitch
          :model-value="enabled"
          :disabled="busy"
          aria-label="启用源"
          @update:model-value="$emit('toggle')"
        />
      </div>
      <div v-if="$slots.default" class="manage-tools"><slot /></div>
    </div>
    <div class="dlg-actions">
      <MiuixButton @click="$emit('update:modelValue', false)">关闭</MiuixButton>
    </div>
  </MiuixDialog>
</template>

<style scoped>
.manage-body {
  display: grid;
  gap: 20px;
}
.source-name {
  margin: 0 0 6px;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.source-url {
  font-size: 12px;
  color: var(--m-color-on-surface-secondary);
  overflow-wrap: anywhere;
}
.enabled-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.manage-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
</style>
