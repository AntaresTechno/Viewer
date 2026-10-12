<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { MiuixButton, MiuixCard, MiuixInput, MiuixText, MiuixSlider } from "miuix-vue";
import PasswordField from "@/components/PasswordField.vue";
import AppearancePanel from "@/components/AppearancePanel.vue";
import { useAuth } from "@/stores/auth";
import { api, errMsg } from "@/api/client";
import { showConfirm } from "@/services/appDialog";

const auth = useAuth();
const $router = useRouter();

const displayName = ref(auth.user?.display_name ?? "");
const email = ref(auth.user?.email ?? "");
const bio = ref(auth.user?.bio ?? "");
const hue = ref(auth.user?.avatar_hue ?? 217);
const profileMsg = ref("");
const profileError = ref("");
const profileBusy = ref(false);
const profileDirty = computed(
  () =>
    displayName.value !== (auth.user?.display_name ?? "") ||
    email.value !== (auth.user?.email ?? "") ||
    bio.value !== (auth.user?.bio ?? "") ||
    Math.round(hue.value) !== (auth.user?.avatar_hue ?? 217),
);

const oldPw = ref("");
const newPw = ref("");
const confirmPw = ref("");
const passwordBusy = ref(false);
const pwMsg = ref("");
const pwError = ref("");

onMounted(async () => {
  const initial = JSON.stringify([displayName.value, email.value, bio.value, hue.value]);
  await auth.refreshMe();
  if (initial === JSON.stringify([displayName.value, email.value, bio.value, hue.value]))
    resetProfile();
});

function resetProfile() {
  displayName.value = auth.user?.display_name ?? "";
  email.value = auth.user?.email ?? "";
  bio.value = auth.user?.bio ?? "";
  hue.value = auth.user?.avatar_hue ?? 217;
  profileMsg.value = "";
  profileError.value = "";
}

async function saveProfile() {
  if (profileBusy.value) return;
  profileMsg.value = "";
  profileError.value = "";
  if (displayName.value.length > 64 || email.value.length > 128 || bio.value.length > 2000) {
    profileError.value = "昵称最多 64 个字符，邮箱最多 128 个字符，简介最多 2000 个字符";
    return;
  }
  profileBusy.value = true;
  const token = auth.token;
  try {
    const user = await api.updateProfile({
      display_name: displayName.value.trim(),
      email: email.value.trim(),
      bio: bio.value,
      avatar_hue: Math.round(hue.value),
    });
    if (auth.token !== token) return;
    auth.setUser({ ...auth.user, ...user });
    resetProfile();
    profileMsg.value = "已保存";
  } catch (e) {
    profileError.value = errMsg(e);
  } finally {
    profileBusy.value = false;
  }
}

async function savePassword() {
  if (passwordBusy.value) return;
  pwError.value = "";
  pwMsg.value = "";
  if (newPw.value.length < 6) {
    pwError.value = "新密码至少 6 位";
    return;
  }
  if (!oldPw.value) {
    pwError.value = "请输入当前密码";
    return;
  }
  if (newPw.value !== confirmPw.value) {
    pwError.value = "两次输入的新密码不一致";
    return;
  }
  passwordBusy.value = true;
  const token = auth.token;
  try {
    const result = await api.changePassword(oldPw.value, newPw.value);
    if (auth.token !== token) return;
    auth.setToken(result.token);
    oldPw.value = "";
    newPw.value = "";
    confirmPw.value = "";
    pwMsg.value = "密码已更新，其他会话需要重新登录";
  } catch (e) {
    pwError.value = errMsg(e);
  } finally {
    passwordBusy.value = false;
  }
}

async function logout() {
  if (!(await showConfirm("确定退出登录？"))) return;
  auth.logout();
  $router.push("/login");
}
</script>

<template>
  <div class="page-me">
    <div class="page-head">
      <div>
        <h2 class="page-title">个人中心</h2>
        <p class="page-sub">账户、外观与安全设置</p>
      </div>
    </div>

    <!-- 身份 -->
    <MiuixCard class="card" :show-indication="false">
      <div class="head">
        <div class="big-avatar" :style="{ background: `hsl(${Math.round(hue)}, 40%, 42%)` }">
          {{ auth.user?.display_name?.slice(0, 1)?.toUpperCase() }}
        </div>
        <div>
          <MiuixText type="title3">{{ auth.user?.display_name }}</MiuixText>
          <div class="sub">
            @{{ auth.user?.username }}
            <span v-if="auth.isSuperuser" class="tag">超级管理员</span>
          </div>
          <div v-if="auth.user?.created_at" class="joined">
            注册于 {{ auth.user.created_at.slice(0, 10) }} · 书架
            {{ auth.user?.shelf_count ?? 0 }} 本
          </div>
        </div>
      </div>
    </MiuixCard>

    <!-- 资料 -->
    <MiuixCard class="card" :show-indication="false">
      <h3>资料</h3>
      <div class="grid">
        <label>昵称<MiuixInput v-model="displayName" :disabled="profileBusy" single-line /></label>
        <label>邮箱<MiuixInput v-model="email" :disabled="profileBusy" single-line /></label>
      </div>
      <label for="profile-bio" class="bio-label"
        >个人简介 <span class="muted">{{ bio.length }} / 2000</span></label
      >
      <textarea id="profile-bio" v-model="bio" rows="3" maxlength="2000" :disabled="profileBusy" />
      <div class="hue-row">
        <span>头像色相</span>
        <MiuixSlider v-model="hue" :disabled="profileBusy" :min="0" :max="360" style="flex: 1" />
        <span class="mono">{{ Math.round(hue) }}°</span>
      </div>
      <div class="row-actions">
        <MiuixButton type="primary" :disabled="profileBusy || !profileDirty" @click="saveProfile">{{
          profileBusy ? "保存中…" : "保存资料"
        }}</MiuixButton>
        <MiuixButton :disabled="profileBusy || !profileDirty" @click="resetProfile"
          >撤销修改</MiuixButton
        >
      </div>
      <div v-if="profileMsg" class="feedback" role="status">{{ profileMsg }}</div>
      <div v-if="profileError" class="feedback error" role="alert">{{ profileError }}</div>
    </MiuixCard>

    <!-- 外观 -->
    <MiuixCard class="card" :show-indication="false">
      <h3>外观</h3>
      <AppearancePanel />
    </MiuixCard>

    <!-- 安全 -->
    <MiuixCard class="card" :show-indication="false">
      <h3>修改密码</h3>
      <p class="sub">更新密码后，其他设备的登录会话会失效。</p>
      <div class="col">
        <PasswordField v-model="oldPw" :disabled="passwordBusy" label="当前密码" />
        <PasswordField
          v-model="newPw"
          :disabled="passwordBusy"
          label="新密码（至少 6 位）"
          autocomplete="new-password"
        />
        <PasswordField
          v-model="confirmPw"
          :disabled="passwordBusy"
          label="确认新密码"
          autocomplete="new-password"
        />
        <div class="row-actions">
          <MiuixButton
            type="primary"
            :disabled="passwordBusy || !oldPw || !newPw || !confirmPw"
            @click="savePassword"
            >{{ passwordBusy ? "更新中…" : "更新密码" }}</MiuixButton
          >
        </div>
        <div v-if="pwMsg" class="feedback" role="status">{{ pwMsg }}</div>
        <div v-if="pwError" class="feedback error" role="alert">{{ pwError }}</div>
      </div>
    </MiuixCard>

    <!-- 更多 -->
    <MiuixCard
      v-if="auth.can('books.replace.read')"
      class="card link-card"
      :show-indication="false"
      @click="$router.push('/replace')"
    >
      <div class="link-row">
        <div>
          <h3 style="margin: 0">净化规则</h3>
          <p class="sub">替换/净化章节正文，支持导入 legado 替换规则</p>
        </div>
        <span class="arrow">›</span>
      </div>
    </MiuixCard>

    <!-- 正文净化插件 -->
    <MiuixCard
      v-if="auth.can('purify.read')"
      class="card link-card"
      :show-indication="false"
      @click="$router.push('/purify')"
    >
      <div class="link-row">
        <div>
          <h3 style="margin: 0">正文净化</h3>
          <p class="sub">规则包（预设 / 乌云净化类导入）· 净化缓存 · 试一试</p>
        </div>
        <span class="arrow">›</span>
      </div>
    </MiuixCard>

    <!-- 危险区：移动端底部标签栏没有退出入口，这里兜底所有端 -->
    <button type="button" class="logout-row" @click="logout">退出登录</button>
  </div>
</template>

<style scoped>
.page-me {
  max-width: 720px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.page-me > .page-head {
  margin-bottom: 0;
}
.card {
  /* 内边距经变量传入内层可见卡片（MiuixCard 结构） */
  --app-card-pad: 22px;
}
.link-card {
  cursor: pointer;
}
.link-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.arrow {
  font-size: 22px;
  color: var(--m-color-on-surface-secondary);
}
.head {
  display: flex;
  gap: 16px;
  align-items: center;
}
.big-avatar {
  width: 64px;
  height: 64px;
  border-radius: 50%;
  color: #fff;
  font-size: 26px;
  font-weight: 800;
  display: grid;
  place-items: center;
  flex: none;
}
.sub {
  color: var(--m-color-on-surface-secondary);
  font-size: 13px;
}
.tag {
  margin-left: 8px;
  background: var(--m-color-primary-container);
  color: var(--m-color-on-primary-container);
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 11px;
}
.joined {
  margin-top: 4px;
  color: var(--m-color-on-background-variant);
  font-size: 12px;
}
h3 {
  margin: 14px 0 10px;
  font-size: 15px;
}
.card h3:first-of-type {
  margin-top: 0;
}
.grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  font-size: 13px;
  color: var(--m-color-on-surface-secondary);
}
@media (max-width: 560px) {
  .page-me {
    gap: 16px;
  }
  .card {
    --app-card-pad: 18px;
  }
  .grid {
    grid-template-columns: 1fr;
  }
}
.bio-label {
  display: block;
  margin-top: 10px;
  font-size: 13px;
  color: var(--m-color-on-surface-secondary);
}
textarea {
  margin-top: 6px;
}
.hue-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
  font-size: 13px;
  color: var(--m-color-on-surface-secondary);
}
.mono {
  width: 40px;
  text-align: right;
}
.row-actions {
  margin-top: 12px;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.row-actions + .feedback {
  margin-top: 14px;
  margin-bottom: 0;
}
.col {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 360px;
}

/* 退出登录：整行幽灵按钮，悬停/按压染错误色 */
.logout-row {
  width: 100%;
  margin-top: 0;
  padding: 12px;
  border: 1px solid color-mix(in srgb, var(--m-color-error) 35%, transparent);
  border-radius: var(--app-radius-input, 12px);
  background: transparent;
  color: var(--m-color-error);
  font-size: 14px;
  font-family: inherit;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s ease-out;
}
.logout-row:hover {
  background: color-mix(in srgb, var(--m-color-error) 8%, transparent);
}
.logout-row:active {
  opacity: 0.7;
}
</style>
