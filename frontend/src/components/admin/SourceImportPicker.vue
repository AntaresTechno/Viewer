<script setup lang="ts">
import { computed, ref } from "vue";
import { MiuixButton } from "miuix-vue";
import type { SourceImportEntry, SourceImportKind } from "@/api/client";

const props = defineProps<{
  items: SourceImportEntry[];
  modelValue: number[];
  disabled?: boolean;
}>();
const emit = defineEmits<{ "update:modelValue": [value: number[]] }>();
const query = ref("");
const kind = ref("");
const labels: Record<SourceImportKind, string> = {
  books: "书源",
  subscriptions: "订阅",
  comic: "漫画",
  audio: "音频",
  video: "视频",
  unknown: "无法识别",
};
const kinds = computed(() => [...new Set(props.items.map((item) => item.kind))]);
const visible = computed(() => {
  const q = query.value.trim().toLowerCase();
  return props.items.filter(
    (item) =>
      (!kind.value || item.kind === kind.value) &&
      (!q || `${item.name} ${item.url} ${item.group}`.toLowerCase().includes(q)),
  );
});
const selected = computed(() => new Set(props.modelValue));
const eligible = computed(() => visible.value.filter((item) => item.selectable));
const selectedCount = computed(
  () => props.items.filter((item) => item.selectable && selected.value.has(item.index)).length,
);
const allVisible = computed(
  () => eligible.value.length > 0 && eligible.value.every((item) => selected.value.has(item.index)),
);
const someVisible = computed(() => eligible.value.some((item) => selected.value.has(item.index)));
function toggle(index: number) {
  if (props.disabled) return;
  emit(
    "update:modelValue",
    selected.value.has(index)
      ? props.modelValue.filter((value) => value !== index)
      : [...props.modelValue, index],
  );
}
function toggleVisible() {
  if (props.disabled) return;
  const indices = eligible.value.map((item) => item.index);
  const removable = new Set(indices);
  emit(
    "update:modelValue",
    allVisible.value
      ? props.modelValue.filter((index) => !removable.has(index))
      : [...new Set([...props.modelValue, ...indices])],
  );
}
</script>

<template>
  <section class="import-picker" aria-label="选择要导入的来源">
    <p class="summary" role="status"
      >共 {{ items.length }} 个来源，已选 {{ selectedCount }} 个<span
        v-if="items.some((item) => !item.selectable)"
        >，不可导入 {{ items.filter((item) => !item.selectable).length }} 个</span
      ></p
    >
    <div class="filters">
      <input
        v-model="query"
        type="search"
        placeholder="搜索名称、分组或地址"
        aria-label="搜索待导入来源"
        :disabled="disabled"
      />
      <select v-model="kind" aria-label="筛选来源类型" :disabled="disabled">
        <option value="">全部类型</option>
        <option v-for="value in kinds" :key="value" :value="value">{{ labels[value] }}</option>
      </select>
    </div>
    <div class="selection-actions">
      <label
        ><input
          type="checkbox"
          :checked="allVisible"
          :indeterminate="someVisible && !allVisible"
          :disabled="disabled || !eligible.length"
          @change="toggleVisible"
        />全选当前列表（{{ eligible.length }}）</label
      >
      <MiuixButton :disabled="disabled || !selectedCount" @click="emit('update:modelValue', [])"
        >清空选择</MiuixButton
      >
    </div>
    <div class="source-list">
      <label
        v-for="item in visible"
        :key="item.index"
        class="source-row"
        :class="{ unavailable: !item.selectable }"
      >
        <input
          type="checkbox"
          :checked="selected.has(item.index)"
          :disabled="disabled || !item.selectable"
          @change="toggle(item.index)"
        />
        <span class="source-info">
          <span class="source-title"
            >{{ item.name }} <span class="kind">{{ labels[item.kind] }}</span></span
          >
          <span v-if="item.group" class="meta">{{ item.group }}</span>
          <span class="meta url">{{ item.url }}</span>
          <span v-if="item.reason" class="reason">{{ item.reason }}</span>
          <span v-for="warning in item.warnings" :key="warning" class="meta">{{ warning }}</span>
        </span>
      </label>
      <p v-if="!visible.length" class="empty">没有匹配的来源</p>
    </div>
    <p class="hint">确认后仅导入已勾选的来源，同地址的已有来源会更新。</p>
  </section>
</template>

<style scoped>
.import-picker {
  min-width: 0;
}
.summary {
  margin: 8px 0 12px;
  font-size: 13px;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.filters input,
.filters select {
  min-width: 0;
  padding: 9px 10px;
  border: 1px solid var(--m-color-outline-variant);
  border-radius: 10px;
  background: var(--m-color-surface);
  color: var(--m-color-on-surface);
  font: inherit;
  font-size: 13px;
}
.filters input {
  flex: 1;
  width: 180px;
}
.selection-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  margin: 10px 0;
  font-size: 13px;
}
.selection-actions label {
  display: flex;
  align-items: center;
  gap: 7px;
}
input[type="checkbox"] {
  width: 16px;
  height: 16px;
  flex-shrink: 0;
  accent-color: var(--m-color-primary);
}
.source-list {
  max-height: 360px;
  overflow-y: auto;
  overscroll-behavior: contain;
  border: 1px solid var(--m-color-outline-variant);
  border-radius: 12px;
}
.source-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px;
  cursor: pointer;
  border-bottom: 1px solid var(--m-color-outline-variant);
}
.source-row:last-child {
  border-bottom: none;
}
.source-row:has(input:checked) {
  background: var(--m-color-secondary-container);
}
.unavailable {
  opacity: 0.65;
  cursor: default;
}
.source-info {
  display: grid;
  gap: 4px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.source-title {
  font-size: 14px;
  font-weight: 600;
}
.kind {
  display: inline-block;
  font-size: 11px;
  font-weight: 400;
  color: var(--m-color-primary);
}
.meta,
.hint,
.empty {
  color: var(--m-color-on-surface-secondary);
  font-size: 12px;
}
.url {
  word-break: break-all;
}
.reason {
  color: var(--m-color-error);
  font-size: 12px;
}
.empty {
  padding: 12px;
  text-align: center;
}
.hint {
  margin-bottom: 0;
}
</style>
