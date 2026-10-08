<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from "vue";
import { api, errMsg } from "@/api/client";
import type { WebViewInput, WebViewSession } from "@/api/client";

const props = defineProps<{ modelValue: boolean; sourceUrl: string; url?: string }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean]; saved: [] }>();
const dialog = ref<HTMLDialogElement>();
const surface = ref<HTMLImageElement>();
const session = ref<WebViewSession>();
const image = ref("");
const title = ref("");
const currentUrl = ref("");
const text = ref("");
const error = ref("");
const busy = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
let generation = 0;
let frameVersion = 0;
let queue = Promise.resolve();
let dragging = false;
let lastMove = 0;

watch(() => [props.modelValue, props.sourceUrl, props.url] as const, async ([open]) => {
  const run = ++generation;
  frameVersion++;
  clearTimeout(timer);
  const previous = session.value;
  session.value = undefined;
  if (previous) void api.webviewClose(previous.id).catch(() => {});
  if (!open) {
    dialog.value?.close();
    busy.value = false;
    return;
  }
  await nextTick();
  if (run !== generation) return;
  dialog.value?.showModal();
  busy.value = true;
  error.value = "";
  image.value = "";
  title.value = "";
  currentUrl.value = "";
  text.value = "";
  dragging = false;
  try {
    const opened = await api.webviewOpen(props.sourceUrl, props.url);
    if (run !== generation) {
      await api.webviewClose(opened.id);
      return;
    }
    session.value = opened;
    await refresh(run);
  } catch (e) {
    if (run === generation) error.value = errMsg(e);
  } finally {
    if (run === generation) busy.value = false;
  }
}, { immediate: true });

async function refresh(run: number) {
  const active = session.value;
  if (!active || run !== generation) return;
  const frame = ++frameVersion;
  clearTimeout(timer);
  try {
    const result = await api.webviewFrame(active.id);
    if (run !== generation || frame !== frameVersion) return;
    image.value = result.image;
    title.value = result.title;
    currentUrl.value = result.url;
  } catch (e) {
    if (run === generation && frame === frameVersion) error.value = errMsg(e);
    return; // Explicit reload retries; do not hammer an expired session.
  }
  if (run === generation && frame === frameVersion) timer = setTimeout(() => void refresh(run), 600);
}

function input(event: WebViewInput) {
  const active = session.value;
  const run = generation;
  if (!active) return;
  queue = queue.then(async () => {
    if (run !== generation) return;
    await api.webviewInput(active.id, event);
  }).catch((e) => { if (run === generation) error.value = errMsg(e); });
}

function pointer(event: PointerEvent, type: "down" | "move" | "up") {
  if (!session.value || !surface.value) return;
  if (type === "move" && (!dragging || performance.now() - lastMove < 50)) return;
  if (type === "down") {
    dragging = true;
    surface.value.setPointerCapture(event.pointerId);
    surface.value.focus();
  }
  lastMove = performance.now();
  const box = surface.value.getBoundingClientRect();
  input({ type,
    x: Math.max(0, Math.min(1000, (event.clientX - box.left) * 1000 / box.width)),
    y: Math.max(0, Math.min(720, (event.clientY - box.top) * 720 / box.height)),
  });
  if (type === "up") dragging = false;
}

function key(event: KeyboardEvent) {
  const keys = ["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
  if (event.isComposing) return;
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "a") {
    event.preventDefault();
    input({ type: "key", key: event.metaKey ? "Meta+A" : "Control+A" });
  } else if (keys.includes(event.key)) {
    event.preventDefault();
    input({ type: "key", key: event.key === "Tab" && event.shiftKey ? "Shift+Tab" : event.key });
  } else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey) {
    event.preventDefault();
    input({ type: "text", text: event.key });
  }
}

function sendText() {
  if (!text.value) return;
  input({ type: "text", text: text.value });
  text.value = "";
  surface.value?.focus();
}

async function reload() {
  const run = generation;
  frameVersion++;
  clearTimeout(timer);
  input({ type: "reload" });
  await queue;
  if (run !== generation) return;
  error.value = "";
  clearTimeout(timer);
  await refresh(run);
}

async function finish() {
  if (busy.value) return;
  const run = generation;
  const active = session.value;
  frameVersion++;
  busy.value = true;
  clearTimeout(timer);
  try {
    await queue;
    if (run !== generation) return;
    if (active) await api.webviewClose(active.id);
    if (run !== generation) return;
    session.value = undefined;
    emit("saved");
    emit("update:modelValue", false);
  } catch (e) {
    if (run !== generation) return;
    error.value = errMsg(e);
    // The session may have expired; allow closing without persisting again.
    if (!session.value) emit("update:modelValue", false);
  } finally {
    if (run === generation) busy.value = false;
  }
}

onBeforeUnmount(() => {
  generation++;
  clearTimeout(timer);
  if (session.value) void api.webviewClose(session.value.id).catch(() => {});
});
</script>

<template>
  <dialog ref="dialog" class="webview-dialog" aria-label="书源网页登录与验证" @cancel.prevent="busy ? emit('update:modelValue', false) : finish()">
    <header>
      <div class="heading"><strong>{{ title || "网页登录与人机验证" }}</strong><span>{{ currentUrl || url || sourceUrl }}</span></div>
      <button :disabled="busy || !session" @click="reload">刷新</button>
      <button :disabled="busy" @click="finish">完成并保存</button>
    </header>
    <p class="hint">直接点击或拖动网页完成登录与验证。中文、粘贴内容可用下方输入框发送到网页当前输入位置。</p>
    <p v-if="busy && !image" role="status">正在打开网页…</p>
    <p v-if="error" class="error" role="alert">{{ error }} <button @click="emit('update:modelValue', false)">关闭</button></p>
    <img v-if="image" ref="surface" :src="image" :alt="title || '交互网页'" tabindex="0" draggable="false"
      @pointerdown.prevent="pointer($event, 'down')" @pointermove.prevent="pointer($event, 'move')"
      @pointerup.prevent="pointer($event, 'up')" @pointercancel="pointer($event, 'up')"
      @keydown="key" @wheel.prevent="input({ type: 'scroll', dx: Math.max(-2000, Math.min(2000, $event.deltaX)), dy: Math.max(-2000, Math.min(2000, $event.deltaY)) })" />
    <form class="text-input" @submit.prevent="sendText">
      <input v-model="text" type="password" autocomplete="off" maxlength="4000" aria-label="发送到网页的文字" placeholder="点击网页输入框后，在这里输入文字（含中文）" />
      <button :disabled="!session || !text">发送文字</button>
    </form>
  </dialog>
</template>

<style scoped>
.webview-dialog { width: min(1080px, 94vw); max-height: 94dvh; padding: 16px; border: 1px solid var(--m-color-outline); border-radius: 16px; background: var(--m-color-surface, white); color: var(--m-color-on-surface, #222); overflow: auto; }
.webview-dialog::backdrop { background: rgb(0 0 0 / 45%); }
header, .text-input { display: flex; align-items: center; gap: 10px; }
.heading { flex: 1; min-width: 0; }
.heading span { display: block; font-size: 12px; overflow-wrap: anywhere; }
button { flex-shrink: 0; border: 1px solid var(--m-color-outline); border-radius: 8px; background: transparent; color: inherit; padding: 8px 12px; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
.hint { font-size: 12px; opacity: .75; }
.error { color: var(--m-color-error, #b3261e); }
img { width: 100%; aspect-ratio: 1000 / 720; display: block; touch-action: none; user-select: none; background: white; }
img:focus-visible { outline: 2px solid var(--m-color-primary); }
.text-input { margin-top: 12px; }
input { flex: 1; min-width: 0; padding: 10px; border: 1px solid var(--m-color-outline); border-radius: 8px; background: transparent; color: inherit; }
@media (max-width: 600px) {
  header { flex-wrap: wrap; }
  .heading { flex-basis: 100%; }
  .webview-dialog { padding: 12px; }
}
</style>
