<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from "vue";
import { api, errMsg } from "@/api/client";
import type { RuleVerification, WebViewInput, WebViewSession } from "@/api/client";

const props = defineProps<{
  modelValue: boolean;
  sourceUrl: string;
  url?: string;
  verification?: RuleVerification;
}>();
const emit = defineEmits<{ "update:modelValue": [value: boolean]; saved: [] }>();
const dialog = ref<HTMLDialogElement>();
const surface = ref<HTMLImageElement>();
const codeInput = ref<HTMLInputElement>();
const session = ref<WebViewSession>();
const image = ref("");
const title = ref("");
const currentUrl = ref("");
const text = ref("");
const error = ref("");
const busy = ref(false);
const now = ref(Date.now());
const clock = setInterval(() => {
  now.value = Date.now();
}, 1000);
let timer: ReturnType<typeof setTimeout> | undefined;
let generation = 0;
let frameVersion = 0;
let queue = Promise.resolve();
let dragging = false;
let lastMove = 0;

async function dispose(id: string) {
  if (props.verification) await api.verificationSubmit(id, undefined, true);
  else await api.webviewClose(id);
}

watch(
  [() => props.modelValue, () => props.sourceUrl, () => props.url, () => props.verification?.id],
  async ([open]) => {
    const run = ++generation;
    frameVersion++;
    clearTimeout(timer);
    const previous = session.value;
    session.value = undefined;
    if (previous) void dispose(previous.id).catch(() => {});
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
      const opened = props.verification
        ? { id: props.verification.id, url: props.sourceUrl, width: 1000, height: 720 }
        : await api.webviewOpen(props.sourceUrl, props.url);
      if (run !== generation) {
        await dispose(opened.id);
        return;
      }
      session.value = opened;
      await refresh(run);
    } catch (e) {
      if (run === generation) error.value = errMsg(e);
    } finally {
      if (run === generation) {
        busy.value = false;
        if (props.verification && !error.value) {
          await nextTick();
          if (run === generation) codeInput.value?.focus();
        }
      }
    }
  },
  { immediate: true },
);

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
    if (
      props.verification &&
      result.image &&
      !codeInput.value?.value &&
      document.activeElement === dialog.value
    ) {
      await nextTick();
      codeInput.value?.focus();
    }
  } catch (e) {
    if (run === generation && frame === frameVersion) {
      const status = (e as { response?: { status?: number } })?.response?.status;
      if (props.verification && (status === 404 || status === 410)) {
        session.value = undefined;
        emit("update:modelValue", false);
      } else error.value = errMsg(e);
    }
    return; // Explicit reload retries; do not hammer an expired session.
  }
  if (run === generation && frame === frameVersion)
    timer = setTimeout(() => void refresh(run), 600);
}

function input(event: WebViewInput) {
  const active = session.value;
  const run = generation;
  if (!active) return;
  queue = queue
    .then(async () => {
      if (run !== generation) return;
      await api.webviewInput(active.id, event);
    })
    .catch((e) => {
      if (run === generation) error.value = errMsg(e);
    });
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
  input({
    type,
    x: Math.max(0, Math.min(1000, ((event.clientX - box.left) * 1000) / box.width)),
    y: Math.max(0, Math.min(720, ((event.clientY - box.top) * 720) / box.height)),
  });
  if (type === "up") dragging = false;
}

function key(event: KeyboardEvent) {
  const keys = [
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
  ];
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

function codeEnter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) event.preventDefault();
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

async function finish(cancel = false) {
  if (busy.value) {
    if (!image.value) {
      // Escape can cancel opening. The watcher disposes any late session.
      generation++;
      frameVersion++;
      clearTimeout(timer);
      const active = session.value;
      session.value = undefined;
      busy.value = false;
      dialog.value?.close();
      emit("update:modelValue", false);
      if (active) void dispose(active.id).catch(() => {});
      else if (props.verification) void dispose(props.verification.id).catch(() => {});
    }
    return;
  }
  const run = generation;
  const active = session.value;
  frameVersion++;
  busy.value = true;
  clearTimeout(timer);
  try {
    await queue;
    if (run !== generation) return;
    if (active) {
      if (props.verification) {
        if (!cancel && !text.value.trim()) {
          error.value = "请输入验证码";
          return;
        }
        await api.verificationSubmit(active.id, cancel ? undefined : text.value, cancel);
      } else await api.webviewClose(active.id);
    }
    if (run !== generation) return;
    session.value = undefined;
    if (!cancel) emit("saved");
    emit("update:modelValue", false);
  } catch (e) {
    if (run !== generation) return;
    error.value = errMsg(e);
    // The session may have expired; allow closing without persisting again.
    if (!session.value) emit("update:modelValue", false);
  } finally {
    if (run === generation) {
      busy.value = false;
      if (session.value && error.value) void refresh(run);
    }
  }
}

onBeforeUnmount(() => {
  generation++;
  clearTimeout(timer);
  clearInterval(clock);
  if (session.value) void dispose(session.value.id).catch(() => {});
});
</script>

<template>
  <dialog
    ref="dialog"
    class="webview-dialog"
    :class="{ 'captcha-dialog': verification }"
    :aria-label="verification ? '书源图片验证码' : '书源网页登录与验证'"
    @cancel.prevent="finish(!!verification)"
  >
    <header>
      <div class="heading"
        ><strong>{{
          verification ? `${verification.sourceName} · 图片验证码` : title || "网页登录与人机验证"
        }}</strong
        ><span>{{
          verification ? "提交后将继续当前操作" : currentUrl || url || sourceUrl
        }}</span></div
      >
      <button v-if="!verification" :disabled="busy || !session" @click="reload">刷新</button>
      <button v-if="!verification" :disabled="busy" @click="finish()">完成并保存</button>
    </header>
    <p class="hint">{{
      verification
        ? "输入图片中的验证码，提交后继续当前操作。取消会结束此书源请求。"
        : "直接点击或拖动网页完成登录与验证。中文、粘贴内容可用下方输入框发送到网页当前输入位置。"
    }}</p>
    <template v-if="verification">
      <div class="captcha-picture">
        <img v-if="image" :src="image" alt="书源提供的验证码图片" class="captcha-image" />
        <span v-else role="status">正在加载验证码…</span>
      </div>
      <p v-if="error" class="error" role="alert"
        >{{ error }}
        <button type="button" :disabled="busy" @click="refresh(generation)">重新加载画面</button></p
      >
      <form class="captcha-form" @submit.prevent="finish()">
        <label for="verification-code">验证码</label>
        <input
          id="verification-code"
          ref="codeInput"
          v-model="text"
          autofocus
          autocomplete="one-time-code"
          autocapitalize="off"
          :spellcheck="false"
          maxlength="256"
          :disabled="busy"
          placeholder="输入验证码"
          @keydown.enter="codeEnter"
        />
        <p class="hint"
          >剩余 {{ Math.max(0, Math.ceil((verification.expiresAt * 1000 - now) / 1000)) }} 秒</p
        >
        <div class="captcha-actions">
          <button type="button" :disabled="busy" @click="finish(true)">取消操作</button>
          <button class="submit-code" :disabled="busy || !session || !image || !text.trim()">{{
            busy ? "提交中…" : "提交并继续"
          }}</button>
        </div>
      </form>
    </template>
    <template v-else>
      <p v-if="busy && !image" role="status">正在打开网页…</p>
      <p v-if="error" class="error" role="alert"
        >{{ error }}
        <button @click="verification ? finish(true) : emit('update:modelValue', false)"
          >关闭</button
        ></p
      >
      <img
        v-if="image"
        ref="surface"
        :src="image"
        :alt="title || '交互网页'"
        tabindex="0"
        draggable="false"
        @pointerdown.prevent="pointer($event, 'down')"
        @pointermove.prevent="pointer($event, 'move')"
        @pointerup.prevent="pointer($event, 'up')"
        @pointercancel="pointer($event, 'up')"
        @keydown="key"
        @wheel.prevent="
          input({
            type: 'scroll',
            dx: Math.max(-2000, Math.min(2000, $event.deltaX)),
            dy: Math.max(-2000, Math.min(2000, $event.deltaY)),
          })
        "
      />
      <form class="text-input" @submit.prevent="sendText">
        <input
          v-model="text"
          :type="verification ? 'text' : 'password'"
          autocomplete="off"
          :maxlength="verification ? 256 : 4000"
          aria-label="发送到网页的文字"
          placeholder="点击网页输入框后，在这里输入文字（含中文）"
        />
        <button :disabled="!session || !text">发送文字</button>
      </form>
    </template>
  </dialog>
</template>

<style scoped>
.webview-dialog {
  width: min(1080px, 94vw);
  max-height: 94dvh;
  padding: 16px;
  border: 1px solid var(--m-color-outline);
  border-radius: 16px;
  background: var(--m-color-surface, white);
  color: var(--m-color-on-surface, #222);
  overflow: auto;
}
.webview-dialog::backdrop {
  background: rgb(0 0 0 / 45%);
}
header,
.text-input {
  display: flex;
  align-items: center;
  gap: 10px;
}
.heading {
  flex: 1;
  min-width: 0;
}
.heading span {
  display: block;
  font-size: 12px;
  overflow-wrap: anywhere;
}
button {
  flex-shrink: 0;
  border: 1px solid var(--m-color-outline);
  border-radius: 8px;
  background: transparent;
  color: inherit;
  padding: 8px 12px;
  cursor: pointer;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
.hint {
  font-size: 12px;
  opacity: 0.75;
}
.error {
  color: var(--m-color-error, #b3261e);
}
img {
  width: 100%;
  aspect-ratio: 1000 / 720;
  display: block;
  touch-action: none;
  user-select: none;
  background: white;
}
img:focus-visible {
  outline: 2px solid var(--m-color-primary);
}
.text-input {
  margin-top: 12px;
}
input {
  flex: 1;
  min-width: 0;
  padding: 10px;
  border: 1px solid var(--m-color-outline);
  border-radius: 8px;
  background: transparent;
  color: inherit;
}
.captcha-dialog {
  width: min(440px, calc(100vw - 48px));
  box-sizing: border-box;
}
.captcha-picture {
  display: grid;
  place-items: center;
  min-height: 100px;
  padding: 12px;
  border-radius: 12px;
  background: var(--m-color-surface-container);
}
.captcha-image {
  width: auto;
  max-width: 100%;
  aspect-ratio: auto;
  touch-action: auto;
}
.captcha-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 16px;
}
.captcha-form input {
  font-size: 16px;
}
.captcha-actions {
  display: flex;
  gap: 10px;
  justify-content: flex-end;
}
.submit-code {
  background: var(--m-color-primary);
  color: var(--m-color-on-primary);
  border-color: transparent;
}
button {
  min-height: 44px;
}
button:focus-visible,
input:focus-visible {
  outline: 2px solid var(--m-color-primary);
  outline-offset: 2px;
}
@media (max-width: 600px) {
  header {
    flex-wrap: wrap;
  }
  .heading {
    flex-basis: 100%;
  }
  .webview-dialog {
    padding: 12px;
  }
}
</style>
