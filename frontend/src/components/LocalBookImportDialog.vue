<script setup lang="ts">
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import { MiuixButton, MiuixDialog } from "miuix-vue";
import { api, errMsg } from "@/api/client";
import type { LocalBookImportResult } from "@/api/client";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean]; imported: [] }>();
const router = useRouter();
type FileEntry = {
  id: number;
  file: File;
  selected: boolean;
  status: "pending" | "uploading" | "done" | "error";
  progress: number;
  error: string;
  result?: LocalBookImportResult;
};
const entries = ref<FileEntry[]>([]);
const busy = ref(false);
const dragOver = ref(false);
const error = ref("");
const fileInput = ref<HTMLInputElement | null>(null);
let nextId = 0;
const open = computed({
  get: () => props.modelValue,
  set: (value) => {
    if (!busy.value) emit("update:modelValue", value);
  },
});
const pending = computed(() =>
  entries.value.filter((entry) => entry.selected && entry.status !== "done"),
);
const completed = computed(() => entries.value.filter((entry) => entry.status === "done"));
const failures = computed(() => entries.value.filter((entry) => entry.status === "error"));

function addFiles(files: FileList | File[]) {
  if (busy.value) return;
  error.value = "";
  const rejected: string[] = [];
  for (const file of Array.from(files)) {
    if (!/\.(txt|epub)$/i.test(file.name)) {
      rejected.push(`${file.name}：只支持 TXT、EPUB`);
      continue;
    }
    if (!file.size || file.size > 50 * 1024 * 1024) {
      rejected.push(`${file.name}：文件为空或超过 50 MB`);
      continue;
    }
    if (
      entries.value.some(
        (entry) =>
          entry.file.name === file.name &&
          entry.file.size === file.size &&
          entry.file.lastModified === file.lastModified,
      )
    )
      continue;
    entries.value.push({
      id: nextId++,
      file,
      selected: true,
      status: "pending",
      progress: 0,
      error: "",
    });
  }
  error.value = rejected.join("\n");
}
function pick(event: Event) {
  const input = event.target as HTMLInputElement;
  if (input.files) addFiles(input.files);
  input.value = "";
}
function drop(event: DragEvent) {
  dragOver.value = false;
  if (event.dataTransfer?.files) addFiles(event.dataTransfer.files);
}
function size(bytes: number) {
  return bytes >= 1024 * 1024
    ? `${(bytes / 1024 / 1024).toFixed(1)} MB`
    : `${Math.max(1, Math.ceil(bytes / 1024))} KB`;
}
async function importFiles() {
  if (busy.value || !pending.value.length) return;
  const chosen = [...pending.value];
  busy.value = true;
  error.value = "";
  let imported = false;
  try {
    for (const entry of chosen) {
      entry.status = "uploading";
      entry.error = "";
      entry.progress = 0;
      try {
        entry.result = await api.localBookImport(entry.file, (percent) => {
          entry.progress = percent;
        });
        entry.status = "done";
        imported = true;
      } catch (e) {
        entry.status = "error";
        entry.error = errMsg(e);
      }
    }
  } finally {
    busy.value = false;
    if (imported) emit("imported");
  }
}
function read(result: LocalBookImportResult) {
  open.value = false;
  void router.push(`/reader?id=${result.id}`);
}
</script>

<template>
  <MiuixDialog v-model="open" title="导入本地书籍" :close-on-click-modal="!busy">
    <div class="import-body">
      <p class="intro">选择 TXT 或 EPUB 文件，导入后自动加入书架，可直接阅读。</p>
      <button
        class="drop-zone"
        :class="{ dragging: dragOver }"
        type="button"
        :disabled="busy"
        @click="fileInput?.click()"
        @dragover.prevent="dragOver = !busy"
        @dragleave="dragOver = false"
        @drop.prevent="drop"
      >
        <span class="drop-title">选择文件或拖到这里</span>
        <span class="drop-hint">支持多选 · TXT / EPUB · 单个文件最大 50 MB</span>
      </button>
      <input
        ref="fileInput"
        hidden
        type="file"
        multiple
        accept=".txt,.epub,text/plain,application/epub+zip"
        @change="pick"
      />
      <div v-if="entries.length" class="list-head">
        <span>已选 {{ pending.length }} 个待导入文件</span>
        <MiuixButton
          :disabled="busy"
          @click="
            entries = [];
            error = '';
          "
          >清空列表</MiuixButton
        >
      </div>
      <div v-if="entries.length" class="file-list" aria-label="待导入书籍">
        <div v-for="entry in entries" :key="entry.id" class="file-row">
          <input
            v-if="entry.status !== 'done'"
            v-model="entry.selected"
            type="checkbox"
            :disabled="busy"
            :aria-label="`导入 ${entry.file.name}`"
          />
          <span v-else class="done-icon" aria-label="导入成功">✓</span>
          <div class="file-info">
            <div class="file-name">{{ entry.result?.name || entry.file.name }}</div>
            <div class="file-meta"
              >{{ entry.file.name.toLowerCase().endsWith(".epub") ? "EPUB" : "TXT" }} ·
              {{ size(entry.file.size) }}</div
            >
            <div v-if="entry.status === 'uploading'" class="file-meta" role="status">{{
              entry.progress < 100 ? `上传中 ${entry.progress}%` : "正在解析书籍…"
            }}</div>
            <progress
              v-if="entry.status === 'uploading'"
              :value="entry.progress"
              max="100"
              aria-label="上传进度"
            />
            <div v-if="entry.result" class="file-meta"
              >{{ entry.result.existed ? "已更新本地书籍" : "已加入书架" }} ·
              {{ entry.result.chapters }} 章</div
            >
            <div v-if="entry.error" class="file-error" role="alert">{{ entry.error }}</div>
          </div>
          <button
            v-if="entry.result"
            type="button"
            class="read-button"
            :disabled="busy"
            @click="read(entry.result)"
            >阅读</button
          >
          <button
            v-else
            type="button"
            class="remove-button"
            :disabled="busy"
            :aria-label="`移除 ${entry.file.name}`"
            @click="entries = entries.filter((item) => item.id !== entry.id)"
            >×</button
          >
        </div>
      </div>
      <p v-if="completed.length || failures.length" class="summary" role="status"
        >已导入 {{ completed.length }} 本<span v-if="failures.length"
          >，失败 {{ failures.length }} 本，可重试失败文件</span
        ></p
      >
      <p v-if="error" class="file-error" role="alert">{{ error }}</p>
      <p class="hint"
        >TXT 自动识别常见编码与章节标题；EPUB
        按书内顺序读取章节。同一文件再次导入会更新本地内容，保留阅读进度。</p
      >
    </div>
    <div class="dlg-actions">
      <MiuixButton :disabled="busy" @click="open = false">{{
        completed.length ? "完成" : "取消"
      }}</MiuixButton>
      <MiuixButton
        v-if="pending.length || !completed.length"
        type="primary"
        :disabled="busy || !pending.length"
        @click="importFiles"
        >{{ busy ? "正在导入…" : `导入所选（${pending.length}）` }}</MiuixButton
      >
    </div>
  </MiuixDialog>
</template>

<style scoped>
.import-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  width: 100%;
  min-width: 0;
  min-height: 0;
  gap: 12px;
  max-height: calc(66.6666dvh - 150px);
  overflow-y: auto;
  overscroll-behavior: contain;
  flex-shrink: 1;
}
.intro,
.hint,
.summary {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.intro,
.hint,
.file-meta {
  color: var(--m-color-on-surface-secondary);
}
.hint {
  font-size: 12px;
}
.drop-zone {
  display: grid;
  gap: 7px;
  padding: 24px 12px;
  border: 1px dashed var(--m-color-outline);
  border-radius: 14px;
  background: var(--m-color-surface-container);
  color: var(--m-color-on-surface);
  cursor: pointer;
  font: inherit;
  text-align: center;
}
.drop-zone:disabled {
  cursor: default;
  opacity: 0.6;
}
.dragging {
  border-color: var(--m-color-primary);
  background: var(--m-color-secondary-container);
}
.drop-title {
  font-size: 15px;
  font-weight: 600;
}
.drop-hint {
  font-size: 12px;
  color: var(--m-color-on-surface-secondary);
}
.list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
}
.file-list {
  border: 1px solid var(--m-color-outline-variant);
  border-radius: 12px;
}
.file-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px;
  border-bottom: 1px solid var(--m-color-outline-variant);
}
.file-row:last-child {
  border-bottom: none;
}
.file-row input {
  margin-top: 3px;
  width: 16px;
  height: 16px;
  flex-shrink: 0;
  accent-color: var(--m-color-primary);
}
.file-info {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: 4px;
  overflow-wrap: anywhere;
}
.file-name {
  font-size: 14px;
  font-weight: 600;
}
.file-meta {
  font-size: 12px;
}
.done-icon {
  color: var(--m-color-primary);
}
.read-button,
.remove-button {
  border: 0;
  background: transparent;
  color: var(--m-color-primary);
  cursor: pointer;
  font: inherit;
  padding: 2px 4px;
  flex-shrink: 0;
}
.remove-button {
  font-size: 20px;
  color: var(--m-color-on-surface-secondary);
}
.file-error {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--m-color-error);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
progress {
  width: 100%;
  height: 6px;
  accent-color: var(--m-color-primary);
}
.dlg-actions {
  flex-wrap: wrap;
  flex-shrink: 0;
}
</style>
