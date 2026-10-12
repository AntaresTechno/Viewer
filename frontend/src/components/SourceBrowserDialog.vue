<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { MiuixButton, MiuixInput } from "miuix-vue";
import { api, errMsg } from "@/api/client";
import type { BrowserLoginSession } from "@/api/client";
import { useBrowserFrames } from "@/composables/useBrowserFrames";
const props = defineProps<{ modelValue: boolean; sourceUrl: string; sourceName: string }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean] }>();
const targetUrl = ref("");
const session = ref<BrowserLoginSession | null>(null);
const frameCanvas = ref<HTMLCanvasElement | null>(null);
const showPreview = ref(false);
const pageVisible = ref(document.visibilityState !== "hidden");
const busy = ref(false);
const error = ref("");
const message = ref("");
let inputQueue = Promise.resolve();
let lastMove = 0;
const frames = useBrowserFrames({
  sessionId: () => session.value?.id,
  canvas: () => frameCanvas.value,
  load: api.legadoBrowserFrame,
  onError: (e) => {
    const status = (e as { response?: { status: number } }).response?.status;
    error.value =
      status === 404 || status === 410
        ? "浏览器会话已关闭或过期，请关闭后重新打开。"
        : "浏览器画面暂时不可用，正在重试…";
    return status !== 404 && status !== 410;
  },
});
const { hasFrame } = frames;

function visibilityChanged() {
  pageVisible.value = document.visibilityState !== "hidden";
}
onMounted(() => document.addEventListener("visibilitychange", visibilityChanged));
watch(
  () => [props.modelValue, session.value?.id, showPreview.value, pageVisible.value],
  () => {
    if (props.modelValue && session.value && showPreview.value && pageVisible.value) frames.start();
    else frames.stop(!session.value || !props.modelValue);
  },
  { flush: "post" },
);
async function start() {
  busy.value = true;
  error.value = "";
  message.value = "";
  try {
    session.value = await api.legadoBrowserStart(props.sourceUrl, targetUrl.value.trim());
    targetUrl.value = session.value.targetUrl;
    message.value = session.value.warning || "";
    showPreview.value = session.value.mode === "webview";
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    busy.value = false;
  }
}
function input(action: Record<string, unknown>) {
  const id = session.value?.id;
  if (!id) return;
  inputQueue = inputQueue.then(async () => {
    if (session.value?.id !== id) return;
    try {
      const result = await api.legadoBrowserInput(id, action);
      if (action.type === "navigate" || action.type === "back") targetUrl.value = result.url;
      error.value = "";
    } catch (e) {
      error.value = errMsg(e);
    }
  });
}
function pointer(event: PointerEvent, type: "down" | "up" | "move") {
  const image = event.currentTarget as HTMLCanvasElement;
  if (type === "move") {
    if (!event.buttons || Date.now() - lastMove < 60) return;
    lastMove = Date.now();
  }
  if (type === "down") {
    image.focus();
    image.setPointerCapture(event.pointerId);
  }
  const rect = image.getBoundingClientRect();
  input({
    type,
    x: Math.max(0, Math.min(1100, ((event.clientX - rect.left) * 1100) / rect.width)),
    y: Math.max(0, Math.min(720, ((event.clientY - rect.top) * 720) / rect.height)),
  });
}
function key(event: KeyboardEvent) {
  if (event.isComposing) return;
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "v") return;
  event.preventDefault();
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "a")
    input({ type: "key", key: event.metaKey ? "Meta+a" : "Control+a" });
  else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey)
    input({ type: "text", text: event.key });
  else if (
    [
      "Enter",
      "Tab",
      "Backspace",
      "Delete",
      "Escape",
      "ArrowLeft",
      "ArrowRight",
      "ArrowUp",
      "ArrowDown",
      "Home",
      "End",
      "PageUp",
      "PageDown",
    ].includes(event.key)
  )
    input({ type: "key", key: event.key === "Tab" && event.shiftKey ? "Shift+Tab" : event.key });
}
function paste(event: ClipboardEvent) {
  event.preventDefault();
  const text = event.clipboardData?.getData("text/plain");
  if (text) input({ type: "text", text });
}
async function sync() {
  if (!session.value) return;
  busy.value = true;
  error.value = "";
  try {
    await inputQueue;
    const result = await api.legadoBrowserSync(session.value.id);
    session.value = null;
    frames.stop(true);
    message.value = `已保存 ${result.cookieDomains} 个域名的登录 Cookie。可返回发现页重新加载该书源。`;
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    busy.value = false;
  }
}
async function close() {
  if (busy.value) return;
  busy.value = true;
  if (session.value) {
    try {
      await api.legadoBrowserClose(session.value.id);
    } catch (e) {
      if (![404, 410].includes((e as { response?: { status: number } }).response?.status ?? 0)) {
        error.value = errMsg(e);
        busy.value = false;
        return;
      }
    }
  }
  session.value = null;
  frames.stop(true);
  busy.value = false;
  emit("update:modelValue", false);
}
watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      error.value = "";
      message.value = "";
    }
  },
);
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", visibilityChanged);
  frames.stop(true);
  if (session.value) void api.legadoBrowserClose(session.value.id).catch(() => {});
});
</script>
<template>
  <Teleport to="body">
    <div v-if="modelValue" class="browser-overlay" @click.self="close">
      <section
        class="browser-dialog"
        role="dialog"
        aria-modal="true"
        :aria-label="`WebView 登录 / 人机验证：${sourceName || sourceUrl}`"
      >
        <header
          ><h3>WebView 登录 / 人机验证：{{ sourceName || sourceUrl }}</h3>
          <button class="close" aria-label="关闭浏览器登录" :disabled="busy" @click="close"
            >×</button
          ></header
        >
        <div class="browser-body">
          <p>打开书源网页，手动登录或完成人机验证，然后点击「保存登录状态」。</p>
          <template v-if="!session">
            <MiuixInput
              v-model="targetUrl"
              label="登录 / 认证网址（留空使用书源登录页或首页）"
              single-line
            />
            <p>首次启动会自动下载开源 Chromium，之后使用本地缓存。</p>
            <MiuixButton :disabled="busy" type="primary" @click="start">{{
              busy ? "正在准备 Chromium，首次下载可能需要几分钟…" : "打开 WebView / Chromium"
            }}</MiuixButton>
          </template>
          <template v-else>
            <p v-if="session.mode === 'native'"
              >独立 Chromium 窗口已打开，可直接在窗口中完成登录。</p
            >
            <a
              v-if="session.novncUrl"
              :href="session.novncUrl"
              target="_blank"
              rel="noopener noreferrer"
              >打开 noVNC 界面 ↗</a
            >
            <div
              ><MiuixButton :aria-pressed="showPreview" @click="showPreview = !showPreview">{{
                showPreview ? "暂停内嵌画面" : "显示内嵌画面"
              }}</MiuixButton></div
            >
            <div v-show="showPreview" class="toolbar">
              <button aria-label="浏览器后退" @click="input({ type: 'back' })">←</button>
              <button aria-label="刷新浏览器网页" @click="input({ type: 'reload' })">↻</button>
              <input
                v-model="targetUrl"
                aria-label="浏览器网址"
                @keydown.enter="input({ type: 'navigate', url: targetUrl })"
              />
              <button @click="input({ type: 'navigate', url: targetUrl })">前往</button>
            </div>
            <canvas
              ref="frameCanvas"
              v-show="showPreview && hasFrame"
              class="webview"
              width="1100"
              height="720"
              aria-label="书源登录浏览器画面"
              tabindex="0"
              @pointerdown.prevent="pointer($event, 'down')"
              @pointerup.prevent="pointer($event, 'up')"
              @pointermove="pointer($event, 'move')"
              @wheel.prevent="
                input({ type: 'wheel', deltaX: $event.deltaX, deltaY: $event.deltaY })
              "
              @keydown="key"
              @paste="paste"
              @compositionend="input({ type: 'text', text: $event.data })"
              >书源登录浏览器画面</canvas
            >
            <p v-if="showPreview && !hasFrame">正在加载浏览器画面…</p>
            <div class="footer"
              ><span
                >认证会话将在
                {{ new Date(session.expiresAt * 1000).toLocaleTimeString() }} 到期</span
              >
              <MiuixButton :disabled="busy" type="primary" @click="sync">{{
                busy ? "保存中…" : "已完成登录 / 验证，保存登录状态"
              }}</MiuixButton></div
            >
          </template>
          <p v-if="message" role="status">{{ message }}</p>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
        </div>
      </section>
    </div>
  </Teleport>
</template>
<style scoped>
.browser-overlay {
  position: fixed;
  inset: 0;
  z-index: 5000;
  background: #0008;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
}
.browser-dialog {
  width: min(1160px, 100%);
  max-height: calc(100vh - 32px);
  max-height: calc(100dvh - 32px);
  overflow: auto;
  background: var(--app-color-surface, #fff);
  color: var(--app-color-text, #222);
  border-radius: 20px;
  box-shadow: 0 16px 60px #0003;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 20px;
  gap: 12px;
}
h3 {
  font-size: 18px;
  margin: 0;
}
.close {
  font-size: 28px;
  background: transparent;
  border: 0;
  color: inherit;
  cursor: pointer;
}
.browser-body {
  padding: 0 20px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
p {
  margin: 0;
}
.toolbar {
  display: flex;
  gap: 8px;
}
.toolbar input {
  min-width: 0;
  flex: 1;
  padding: 8px;
}
.toolbar button {
  padding: 6px 12px;
  cursor: pointer;
}
.webview {
  display: block;
  width: 100%;
  aspect-ratio: 1100 / 720;
  border: 1px solid #8885;
  object-fit: contain;
  touch-action: none;
}
.webview:focus {
  outline: 2px solid var(--app-color-primary, #6750a4);
}
.footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.footer span {
  font-size: 12px;
  opacity: 0.7;
}
.error {
  color: var(--m-color-error, #b3261e);
}
</style>
