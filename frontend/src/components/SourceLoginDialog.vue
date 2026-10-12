<script setup lang="ts">
/**
 * 书源登录对话框（legado 书源）。
 *
 * 对齐 legado 的 SourceLogin 流程：
 * - form 模式：按 loginUi 渲染表单（text/password/select/toggle/button），
 *   「登录」= 保存 loginInfo 并执行书源 login() JS，展示 JS 日志；
 * - web 模式：给出登录网址 + 手工 Cookie；远程登录见书源管理的浏览器入口；
 * - 登录头 / Cookie 状态展示与清除。
 */
import { computed, reactive, ref, watch } from "vue";
import { MiuixButton, MiuixDialog, MiuixInput } from "miuix-vue";
import { api, errMsg } from "@/api/client";
import type { LoginForm, LoginRow } from "@/api/client";
import PasswordField from "@/components/PasswordField.vue";
import SourceBrowserDialog from "@/components/SourceBrowserDialog.vue";
import WebViewDialog from "@/components/WebViewDialog.vue";
import { useAuth } from "@/stores/auth";
import { useRequestGate } from "@/composables/useRequestGate";

const props = defineProps<{
  modelValue: boolean;
  sourceUrl: string;
  sourceName: string;
}>();
const emit = defineEmits<{ "update:modelValue": [v: boolean] }>();

const loading = ref(false);
const busy = ref(false);
const error = ref("");
const form = ref<LoginForm | null>(null);
const values = reactive<Record<string, string>>({});
const log = ref<string[]>([]);
const cookieInput = ref("");
const cookieUrl = ref("");
const showHeader = ref(false);
const showCookie = ref(false);
const showBrowser = ref(false);
const auth = useAuth();
const session = useRequestGate();
const formRequest = useRequestGate();
let isSessionCurrent = () => false;
const webviewOpen = ref(false);
const webviewUrl = ref("");
const webviewTarget = ref("");
const webviewAvailable = computed(
  () => !!form.value?.webView && auth.can("webview.use") && auth.can("legado.login"),
);

/** Cookie 默认归属域名：去掉 #fragment（如 reading.snssdk.com#mgz0326 → reading.snssdk.com）。 */
const defaultCookieUrl = computed(() => {
  const u = props.sourceUrl || "";
  return (u.split("#")[0] || u).trim();
});
watch(
  () => [props.modelValue, props.sourceUrl] as const,
  ([open]) => {
    session.invalidate();
    formRequest.invalidate();
    closeInner();
    cookieUrl.value = defaultCookieUrl.value;
    if (open) {
      isSessionCurrent = session.start();
      void load();
    }
  },
  { immediate: true },
);

function closeInner() {
  webviewOpen.value = false;
  webviewTarget.value = "";
  webviewUrl.value = "";
  form.value = null;
  error.value = "";
  log.value = [];
  cookieInput.value = "";
  showHeader.value = false;
  showCookie.value = false;
  showBrowser.value = false;
  busy.value = false;
  loading.value = false;
  for (const key of Object.keys(values)) delete values[key];
}

async function load() {
  const isCurrent = formRequest.start();
  loading.value = true;
  error.value = "";
  log.value = [];
  try {
    const f = await api.legadoLoginForm(props.sourceUrl);
    if (!isCurrent()) return;
    form.value = f;
    webviewTarget.value = f.webUrl || defaultCookieUrl.value;
    for (const k of Object.keys(values)) delete values[k];
    Object.assign(values, f.values);
    cookieInput.value = f.cookie || "";
  } catch (e) {
    if (isCurrent()) error.value = errMsg(e);
  } finally {
    if (isCurrent()) loading.value = false;
  }
}

async function runBusy(fn: (source: string, isCurrent: () => boolean) => Promise<void>) {
  if (busy.value || loading.value || !props.modelValue) return;
  const isCurrent = isSessionCurrent;
  const source = props.sourceUrl;
  busy.value = true;
  error.value = "";
  try {
    await fn(source, isCurrent);
  } catch (e) {
    if (isCurrent()) error.value = errMsg(e);
  } finally {
    if (isCurrent()) busy.value = false;
  }
}

function applyResult(
  res: {
    error?: string | null;
    log?: string[];
    values?: Record<string, string>;
    openUrl?: string | null;
  },
  isCurrent: () => boolean,
) {
  if (!isCurrent()) return;
  log.value = res.log ?? [];
  if (res.error) error.value = res.error;
  if (res.values) {
    for (const k of Object.keys(values)) delete values[k];
    Object.assign(values, res.values);
  }
  if (res.openUrl) openWebUrl(res.openUrl);
  void refreshStatus();
}

async function refreshStatus(source = props.sourceUrl, isSession = isSessionCurrent) {
  const isCurrent = formRequest.start();
  try {
    const f = await api.legadoLoginForm(source);
    if (!isSession() || !isCurrent()) return;
    form.value = f;
    if (Object.keys(values).length === 0) Object.assign(values, f.values);
  } catch {
    /* 状态刷新失败不打断主流程 */
  }
}

const doLogin = () =>
  runBusy(async (source, isCurrent) => {
    applyResult(await api.legadoLoginSubmit(source, { ...values }), isCurrent);
  });

const doRowAction = (row: LoginRow) =>
  runBusy(async (source, isCurrent) => {
    applyResult(await api.legadoLoginAction(source, row.name), isCurrent);
  });

const doSaveCookie = () =>
  runBusy(async (source, isCurrent) => {
    const r = await api.legadoLoginCookie(source, cookieInput.value.trim(), cookieUrl.value);
    if (!isCurrent()) return;
    cookieInput.value = r.cookie;
    await refreshStatus(source, isCurrent);
  });

const doRemoveHeader = () =>
  runBusy(async (source, isCurrent) => {
    await api.legadoLoginHeaderRemove(source);
    if (!isCurrent()) return;
    await refreshStatus(source, isCurrent);
    if (!isCurrent()) return;
    cookieInput.value = form.value?.cookie || "";
  });

const doLogout = () =>
  runBusy(async (source, isCurrent) => {
    applyResult(await api.legadoLoginSubmit(source, null), isCurrent);
    if (isCurrent()) await refreshStatus(source, isCurrent);
  });

function toggleValue(row: LoginRow) {
  const chars = row.chars ?? [];
  const off = chars[0] ?? "false";
  const on = chars[1] ?? "true";
  values[row.name] = values[row.name] === on ? off : on;
}

function openWebUrl(url?: string) {
  const target = url || webviewTarget.value || form.value?.webUrl || defaultCookieUrl.value;
  if (webviewAvailable.value) {
    webviewUrl.value = target;
    webviewOpen.value = true;
  } else if (!url && auth.can("books.sources.manage")) showBrowser.value = true;
  else if (target) window.open(target, "_blank", "noopener,noreferrer");
}

async function webviewSaved() {
  const isCurrent = isSessionCurrent;
  await refreshStatus(props.sourceUrl, isCurrent);
  if (isCurrent()) cookieInput.value = form.value?.cookie || "";
}
</script>

<template>
  <MiuixDialog
    :model-value="modelValue"
    :title="`登录书源：${sourceName || sourceUrl}`"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="dlg">
      <MiuixButton
        v-if="auth.can('books.sources.manage') && !webviewAvailable"
        @click="showBrowser = true"
        >独立浏览器登录 / 人机验证</MiuixButton
      >
      <div v-if="loading" class="empty">加载中…</div>
      <template v-else-if="form">
        <MiuixInput
          v-if="webviewAvailable"
          v-model="webviewTarget"
          label="登录 / 验证网址"
          single-line
        />
        <div v-if="webviewAvailable" class="btn-row">
          <MiuixButton :disabled="busy" @click="openWebUrl()">WebView 登录 / 人机验证</MiuixButton>
        </div>
        <div v-if="form.mode === 'none'" class="empty">
          该书源未配置登录（无 loginUrl / loginUi）。
        </div>

        <!-- 登录表单（loginUi） -->
        <template v-if="form.mode === 'form'">
          <div v-for="row in form.rows" :key="row.name" class="row">
            <MiuixInput
              v-if="row.type === 'text'"
              v-model="values[row.name]"
              :label="row.title"
              single-line
            />
            <PasswordField
              v-else-if="row.type === 'password'"
              v-model="values[row.name]"
              :label="row.title"
            />
            <div v-else-if="row.type === 'select'" class="sel-wrap">
              <label class="row-label" :for="`sel-${row.name}`">{{ row.title }}</label>
              <div class="sel-outer">
                <select :id="`sel-${row.name}`" v-model="values[row.name]" class="sel">
                  <option v-for="c in row.chars ?? []" :key="c" :value="c">{{ c }}</option>
                </select>
                <span class="caret" aria-hidden="true"></span>
              </div>
            </div>
            <div v-else-if="row.type === 'toggle'" class="toggle-row">
              <span class="row-label">{{ row.title }}</span>
              <button type="button" class="tgl" @click="toggleValue(row)">
                {{ values[row.name] || row.chars?.[0] || "false" }}
              </button>
            </div>
            <div v-else-if="row.type === 'button'" class="btn-row">
              <MiuixButton type="secondary" :disabled="busy" @click="doRowAction(row)">{{
                row.title
              }}</MiuixButton>
            </div>
          </div>

          <MiuixButton type="primary" class="login-btn" :disabled="busy" @click="doLogin">
            {{ busy ? "登录中…" : "登 录" }}
          </MiuixButton>

          <button
            type="button"
            class="linkbtn"
            :disabled="busy"
            @click="showCookie = !showCookie"
            >{{ showCookie ? "收起 Cookie 登录" : "⟨/⟩ 手工粘贴 Cookie（账号会话）" }}</button
          >
          <template v-if="showCookie">
            <p class="hint">
              若书源需要登录后的 Cookie，可从对应网站复制并粘贴保存。 Cookie
              仅写入下方归属域名；跨域登录由书源自己的规则处理。
            </p>
            <MiuixInput v-model="cookieUrl" label="Cookie 归属域名" single-line />
            <textarea
              v-model="cookieInput"
              rows="3"
              placeholder="粘贴 Cookie，如：sessionid=xxx; ttwid=yyy"
            ></textarea>
            <div class="btn-row">
              <MiuixButton type="primary" :disabled="busy" @click="doSaveCookie">
                保存 Cookie
              </MiuixButton>
            </div>
          </template>
        </template>

        <!-- Web 模式：登录网址 + 手工 Cookie -->
        <template v-else-if="form.mode === 'web'">
          <p class="hint">
            该书源需要网页登录。
            <template v-if="webviewAvailable"
              >点击「WebView 登录 / 人机验证」完成登录并保存状态，或打开</template
            >
            <template v-else>打开</template>
            <a :href="form.webUrl || '#'" target="_blank" rel="noopener">登录网址</a>
            完成登录后，从浏览器复制 Cookie 粘贴保存。
          </p>
          <div v-if="form.webUrl" class="btn-row">
            <MiuixButton v-if="!webviewAvailable" type="secondary" @click="openWebUrl()">
              打开登录页
            </MiuixButton>
          </div>
          <textarea
            v-model="cookieInput"
            rows="3"
            placeholder="粘贴 Cookie，如：uid=1; token=abc"
          ></textarea>
          <div class="btn-row">
            <MiuixButton type="primary" :disabled="busy" @click="doSaveCookie">
              保存 Cookie
            </MiuixButton>
          </div>
        </template>

        <!-- 登录头 / Cookie 状态 -->
        <div class="status">
          <span class="chip" :class="{ ok: form.hasInfo }">
            {{ form.hasInfo ? "已保存登录信息" : "未保存登录信息" }}
          </span>
          <span class="chip" :class="{ ok: form.hasLoginHeader }">
            {{ form.hasLoginHeader ? "有登录头" : "无登录头" }}
          </span>
          <button
            v-if="form.hasLoginHeader"
            class="linkbtn"
            type="button"
            @click="showHeader = !showHeader"
            >{{ showHeader ? "隐藏登录头" : "查看登录头" }}</button
          >
        </div>
        <pre v-if="showHeader && form.loginHeader" class="mono">{{ form.loginHeader }}</pre>

        <div v-if="error" class="err">{{ error }}</div>
        <pre v-if="log.length" class="mono log">{{ log.join("\n") }}</pre>
      </template>
    </div>

    <div class="dlg-actions">
      <button
        v-if="form?.hasLoginHeader"
        class="linkbtn danger"
        type="button"
        :disabled="busy"
        @click="doRemoveHeader"
        >清除登录头</button
      >
      <button
        v-if="form?.hasInfo"
        class="linkbtn danger"
        type="button"
        :disabled="busy"
        @click="doLogout"
        >退出登录</button
      >
      <span class="spacer"></span>
      <MiuixButton @click="emit('update:modelValue', false)">关闭</MiuixButton>
    </div>
  </MiuixDialog>
  <SourceBrowserDialog
    v-if="showBrowser"
    v-model="showBrowser"
    :source-url="sourceUrl"
    :source-name="sourceName"
  />
  <WebViewDialog
    v-if="webviewOpen"
    v-model="webviewOpen"
    :source-url="sourceUrl"
    :url="webviewUrl"
    @saved="webviewSaved"
  />
</template>

<style scoped>
.dlg {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.row {
  display: flex;
  flex-direction: column;
}
.row-label {
  font-size: 12px;
  color: var(--m-color-on-surface-secondary);
  margin-bottom: 4px;
}
.sel-wrap {
  display: flex;
  flex-direction: column;
}
.sel-outer {
  position: relative;
  display: inline-flex;
  align-items: center;
  max-width: 100%;
}
.sel {
  appearance: none;
  -webkit-appearance: none;
  border: 1px solid var(--m-color-outline);
  border-radius: var(--app-radius-input, 10px);
  background: transparent;
  color: var(--m-color-on-surface);
  font: inherit;
  font-size: 14px;
  padding: 8px 34px 8px 12px;
  cursor: pointer;
  width: 100%;
}
.sel:focus-visible {
  outline: none;
  border-color: var(--m-color-primary);
  box-shadow: 0 0 0 1px var(--m-color-primary);
}
.caret {
  position: absolute;
  right: 13px;
  width: 8px;
  height: 8px;
  border-right: 2px solid var(--m-color-on-surface-secondary);
  border-bottom: 2px solid var(--m-color-on-surface-secondary);
  transform: translateY(-2px) rotate(45deg);
  pointer-events: none;
}
.toggle-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.tgl {
  border: 1px solid var(--m-color-outline);
  background: transparent;
  color: var(--m-color-on-surface);
  border-radius: 999px;
  font: inherit;
  font-size: 13px;
  padding: 6px 16px;
  cursor: pointer;
}
.btn-row {
  display: flex;
  gap: 8px;
}
.login-btn {
  margin-top: 4px;
}
.status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.chip {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--m-color-secondary-container);
  color: var(--m-color-on-secondary-container);
  font-size: 12px;
  opacity: 0.6;
}
.chip.ok {
  opacity: 1;
}
.hint {
  font-size: 12px;
  color: var(--m-color-on-background-variant);
}
textarea {
  width: 100%;
  font-family: Consolas, monospace;
  font-size: 12px;
}
.mono {
  font-family: Consolas, monospace;
  font-size: 12px;
  background: var(--m-color-surface-container, rgba(127, 127, 127, 0.08));
  border-radius: 8px;
  padding: 8px 10px;
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 160px;
  overflow: auto;
}
.log {
  color: var(--m-color-on-surface-secondary);
}
.err {
  font-size: 13px;
  color: var(--m-color-error, #b3261e);
}
.empty {
  text-align: center;
  font-size: 13px;
  color: var(--m-color-on-surface-secondary);
  padding: 12px 0;
}
.dlg-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}
.linkbtn {
  border: 0;
  background: transparent;
  color: var(--m-color-primary);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  padding: 4px 2px;
}
.linkbtn:hover {
  text-decoration: underline;
}
.linkbtn.danger {
  color: var(--m-color-error, #b3261e);
}
.spacer {
  flex: 1;
}
</style>
