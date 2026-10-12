<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import {
  MiuixButton,
  MiuixCard,
  MiuixCheckbox,
  MiuixDialog,
  MiuixInput,
  MiuixSwitch,
} from "miuix-vue";
import { api, errMsg } from "@/api/client";
import type { RoleItem, UserPublic } from "@/api/client";
import { useAuth } from "@/stores/auth";
import { useRequestGate } from "@/composables/useRequestGate";
import { showAlert, showConfirm } from "@/services/appDialog";
import { hasPermission } from "@/utils/permissions";
import { formatDateTime } from "@/utils/dateTime";
import BatchActionBar from "@/components/admin/BatchActionBar.vue";
import PasswordField from "@/components/PasswordField.vue";

const auth = useAuth();
const gate = useRequestGate();
const users = ref<UserPublic[]>([]);
const roles = ref<RoleItem[]>([]);
const loading = ref(true);
const error = ref("");
const notice = ref("");
const keyword = ref("");
const search = ref("");
const status = ref("");
const page = ref(1);
const total = ref(0);
const size = 20;
const pages = computed(() => Math.max(1, Math.ceil(total.value / size)));
const selectedIds = ref<number[]>([]);
const batchBusy = ref(false);
const rowBusy = ref(new Set<number>());
const formBusy = ref(false);
const busy = computed(() => batchBusy.value || formBusy.value || rowBusy.value.size > 0);
const showEditor = ref(false);
const editing = ref<UserPublic | null>(null);
const fName = ref("");
const fDisplay = ref("");
const fEmail = ref("");
const fPassword = ref("");
const fRoles = ref<number[]>([]);
const fSuper = ref(false);
const formError = ref("");
const resetTarget = ref<UserPublic | null>(null);
const resetPw = ref("");
const resetErr = ref("");
const assignableRoles = computed(() =>
  roles.value.filter(
    (role) =>
      auth.isSuperuser ||
      role.permissions.every((key) => hasPermission(auth.user?.permissions ?? [], key)),
  ),
);

async function load() {
  const current = gate.start();
  loading.value = true;
  error.value = "";
  try {
    const [u, r] = await Promise.all([
      api.usersList(
        search.value,
        page.value,
        size,
        status.value === "" ? undefined : status.value === "active",
      ),
      auth.can("roles.read") ? api.rolesList() : Promise.resolve({ items: [] as RoleItem[] }),
    ]);
    if (!current()) return;
    users.value = u.items;
    roles.value = r.items;
    total.value = u.total;
    if (page.value > pages.value) {
      page.value = pages.value;
      await load();
      return;
    }
    selectedIds.value = selectedIds.value.filter((id) => u.items.some((user) => user.id === id));
  } catch (e) {
    if (current()) error.value = errMsg(e);
  } finally {
    if (current()) loading.value = false;
  }
}
onMounted(load);

function filter() {
  if (busy.value) return;
  search.value = keyword.value.trim();
  page.value = 1;
  selectedIds.value = [];
  void load();
}
function changePage(next: number) {
  page.value = next;
  selectedIds.value = [];
  void load();
}
function openEditor(user: UserPublic | null = null) {
  editing.value = user;
  fName.value = user?.username ?? "";
  fDisplay.value = user?.display_name ?? "";
  fEmail.value = user?.email ?? "";
  fPassword.value = "";
  fSuper.value = user?.is_superuser ?? false;
  fRoles.value = user
    ? [...user.role_ids]
    : assignableRoles.value.filter((role) => role.name === "user").map((role) => role.id);
  formError.value = "";
  showEditor.value = true;
}
async function saveUser() {
  if (formBusy.value) return;
  formError.value = "";
  if (
    !editing.value &&
    (fName.value.trim().length < 2 || /\s/.test(fName.value.trim()) || fPassword.value.length < 6)
  ) {
    formError.value = "用户名至少 2 个字符且不含空格，密码至少 6 位";
    return;
  }
  formBusy.value = true;
  try {
    const body: Record<string, unknown> = {
      display_name: fDisplay.value.trim(),
      email: fEmail.value.trim(),
    };
    if (auth.can("roles.read")) body.role_ids = [...fRoles.value];
    if (auth.isSuperuser) body.is_superuser = fSuper.value;
    if (editing.value) {
      const result = await api.userUpdate(editing.value.id, body);
      if (result.id === auth.user?.id) await auth.refreshMe();
      notice.value = "用户资料已更新";
    } else {
      await api.userCreate({ ...body, username: fName.value.trim(), password: fPassword.value });
      notice.value = "用户已创建";
    }
    showEditor.value = false;
    fPassword.value = "";
    await load();
  } catch (e) {
    formError.value = errMsg(e);
  } finally {
    formBusy.value = false;
  }
}
function manageable(user: UserPublic) {
  return auth.isSuperuser || !user.is_superuser;
}
function roleName(id: number) {
  return roles.value.find((role) => role.id === id)?.name ?? `权限组 #${id}`;
}

async function toggleActive(user: UserPublic) {
  if (busy.value) return;
  rowBusy.value.add(user.id);
  try {
    const result = await api.userUpdate(user.id, { is_active: !user.is_active });
    Object.assign(user, result);
    notice.value = result.is_active ? "账号已启用" : "账号已停用";
    await load();
  } catch (e) {
    await showAlert(errMsg(e));
  } finally {
    rowBusy.value.delete(user.id);
  }
}
function openReset(user: UserPublic) {
  resetPw.value = "";
  resetErr.value = "";
  resetTarget.value = user;
}
async function doReset() {
  if (!resetTarget.value || formBusy.value) return;
  resetErr.value = "";
  if (resetPw.value.length < 6) {
    resetErr.value = "密码至少 6 位";
    return;
  }
  formBusy.value = true;
  try {
    await api.userResetPassword(resetTarget.value.id, resetPw.value);
    resetTarget.value = null;
    resetPw.value = "";
    notice.value = "密码已重置，该用户的旧会话已失效";
  } catch (e) {
    resetErr.value = errMsg(e);
  } finally {
    formBusy.value = false;
  }
}
async function removeUser(user: UserPublic) {
  if (
    busy.value ||
    !(await showConfirm(
      `确定删除用户 ${user.username}？其收藏、进度和个人数据将一并删除，该操作不能撤销。`,
      { title: "删除用户", confirmText: "删除", danger: true },
    ))
  )
    return;
  rowBusy.value.add(user.id);
  try {
    await api.userDelete(user.id);
    notice.value = "用户已删除";
    await load();
  } catch (e) {
    await showAlert(errMsg(e));
  } finally {
    rowBusy.value.delete(user.id);
  }
}
const selectableIds = computed(() =>
  users.value
    .filter((user) => manageable(user) && user.id !== auth.user?.id)
    .map((user) => user.id),
);
const allSelected = computed(
  () =>
    selectableIds.value.length > 0 &&
    selectableIds.value.every((id) => selectedIds.value.includes(id)),
);
function toggleSelected(id: number) {
  selectedIds.value = selectedIds.value.includes(id)
    ? selectedIds.value.filter((value) => value !== id)
    : [...selectedIds.value, id];
}
function toggleAll() {
  selectedIds.value = allSelected.value ? [] : [...selectableIds.value];
}
async function batchAction(action: "enable" | "disable" | "delete") {
  const ids = [...selectedIds.value];
  if (!ids.length || busy.value) return;
  if (
    action !== "enable" &&
    !(await showConfirm(
      `${action === "delete" ? "删除" : "停用"}选中的 ${ids.length} 个用户？${action === "delete" ? "他们的收藏、进度和个人数据将一并删除，不能撤销。" : ""}`,
      { title: "批量操作", confirmText: action === "delete" ? "删除" : "停用", danger: true },
    ))
  )
    return;
  batchBusy.value = true;
  try {
    if (action === "delete") await api.usersDelete(ids);
    else await api.usersSetActive(ids, action === "enable");
    selectedIds.value = [];
    notice.value = "批量操作已完成";
    await load();
  } catch (e) {
    await showAlert(errMsg(e));
  } finally {
    batchBusy.value = false;
  }
}
</script>

<template>
  <section class="admin-page">
    <div class="page-head">
      <div
        ><h2 class="page-title">用户管理</h2
        ><p class="page-sub">管理账号资料、登录状态与权限分配</p></div
      >
      <MiuixButton
        v-if="auth.can('users.create')"
        type="primary"
        :disabled="busy || loading"
        @click="openEditor()"
        >新建用户</MiuixButton
      >
    </div>
    <form class="admin-toolbar" @submit.prevent="filter">
      <input
        v-model="keyword"
        class="control-input search-input"
        aria-label="搜索用户"
        placeholder="搜索用户名、昵称或邮箱"
        maxlength="128"
      />
      <select
        v-model="status"
        class="control-input"
        aria-label="账号状态"
        :disabled="busy"
        @change="filter"
      >
        <option value="">全部状态</option
        ><option value="active">已启用</option
        ><option value="inactive">已停用</option>
      </select>
      <MiuixButton :disabled="busy" @click="filter">搜索</MiuixButton>
      <span class="muted">共 {{ total }} 个账号</span>
    </form>
    <div v-if="error" class="feedback error" role="alert"
      >{{ error }} <button class="linkbtn" @click="load">重试</button></div
    >
    <div v-if="notice" class="feedback" role="status">{{ notice }}</div>
    <BatchActionBar
      v-if="auth.can('users.update') || auth.can('users.delete')"
      :selected-count="selectedIds.length"
      :total-count="selectableIds.length"
      :all-selected="allSelected"
      :busy="busy || loading"
      :show-enable="auth.can('users.update')"
      :show-disable="auth.can('users.update')"
      :show-delete="auth.can('users.delete')"
      @toggle-all="toggleAll"
      @clear="selectedIds = []"
      @enable="batchAction('enable')"
      @disable="batchAction('disable')"
      @delete="batchAction('delete')"
    />
    <MiuixCard :show-indication="false" class="admin-table-card">
      <div class="table-scroll" :aria-busy="loading">
        <table class="md-table users-table">
          <thead
            ><tr
              ><th v-if="auth.can('users.update') || auth.can('users.delete')" class="select-cell"
                >选择</th
              ><th>账号</th><th>状态</th><th>权限组</th><th>最近登录</th><th>操作</th></tr
            ></thead
          >
          <tbody>
            <tr v-for="user in users" :key="user.id">
              <td v-if="auth.can('users.update') || auth.can('users.delete')" class="select-cell">
                <MiuixCheckbox
                  :model-value="selectedIds.includes(user.id)"
                  :disabled="busy || loading || !selectableIds.includes(user.id)"
                  :aria-label="`选择用户 ${user.username}`"
                  @update:model-value="toggleSelected(user.id)"
                />
              </td>
              <td
                ><div class="account-cell"
                  ><span
                    class="account-avatar"
                    :style="{ background: `hsl(${user.avatar_hue}, 40%, 42%)` }"
                    >{{ (user.display_name || user.username).slice(0, 1).toUpperCase() }}</span
                  >
                  <div
                    ><strong>{{ user.display_name }}</strong
                    ><span v-if="user.id === auth.user?.id" class="status-chip">我</span>
                    <div class="muted">@{{ user.username }} · #{{ user.id }}</div
                    ><div v-if="user.email" class="muted">{{ user.email }}</div></div
                  ></div
                ></td
              >
              <td
                ><div class="account-status"
                  ><MiuixSwitch
                    :model-value="user.is_active"
                    :disabled="
                      !auth.can('users.update') ||
                      !manageable(user) ||
                      user.id === auth.user?.id ||
                      busy ||
                      loading
                    "
                    :aria-label="`${user.username} 的账号状态`"
                    @update:model-value="toggleActive(user)"
                  /><span class="muted">{{ user.is_active ? "已启用" : "已停用" }}</span></div
                ></td
              >
              <td
                ><span v-if="user.is_superuser" class="status-chip">超级管理员</span
                ><span v-for="id in user.role_ids" :key="id" class="role-chip">{{
                  roleName(id)
                }}</span
                ><span v-if="!user.is_superuser && !user.role_ids.length" class="muted"
                  >未分配</span
                ></td
              >
              <td class="muted">{{ formatDateTime(user.last_login_at) }}</td>
              <td class="table-actions">
                <button
                  v-if="auth.can('users.update') && manageable(user)"
                  class="linkbtn"
                  :disabled="busy || loading"
                  @click="openEditor(user)"
                  >编辑</button
                >
                <button
                  v-if="
                    auth.can('users.reset_password') &&
                    manageable(user) &&
                    user.id !== auth.user?.id
                  "
                  class="linkbtn"
                  :disabled="busy || loading"
                  @click="openReset(user)"
                  >重置密码</button
                >
                <button
                  v-if="auth.can('users.delete') && manageable(user) && user.id !== auth.user?.id"
                  class="linkbtn danger"
                  :disabled="busy || loading"
                  @click="removeUser(user)"
                  >删除</button
                >
                <RouterLink v-if="user.id === auth.user?.id" to="/me" class="linkbtn"
                  >个人设置</RouterLink
                >
              </td>
            </tr>
          </tbody>
        </table>
        <div v-if="loading" class="admin-empty" role="status">正在加载用户…</div>
        <div v-else-if="!users.length && !error" class="admin-empty">{{
          search || status ? "没有符合条件的用户，请调整筛选条件。" : "暂无用户。"
        }}</div>
      </div>
    </MiuixCard>
    <div class="admin-pagination"
      ><span class="muted">第 {{ page }} / {{ pages }} 页 · 每页 {{ size }} 个账号</span>
      <div
        ><MiuixButton :disabled="page <= 1 || loading || busy" @click="changePage(page - 1)"
          >上一页</MiuixButton
        ><MiuixButton :disabled="page >= pages || loading || busy" @click="changePage(page + 1)"
          >下一页</MiuixButton
        ></div
      ></div
    >

    <MiuixDialog
      :model-value="showEditor"
      :title="editing ? '编辑用户' : '新建用户'"
      @update:model-value="
        (v: boolean) => {
          if (!formBusy) {
            showEditor = v;
            if (!v) fPassword = '';
          }
        }
      "
    >
      <div class="admin-form" :aria-busy="formBusy">
        <p v-if="editing" class="muted"
          >@{{ editing.username }} · 注册于 {{ formatDateTime(editing.created_at) }}</p
        >
        <MiuixInput
          v-if="!editing"
          v-model="fName"
          :disabled="formBusy"
          label="用户名"
          single-line
        />
        <MiuixInput v-model="fDisplay" :disabled="formBusy" label="昵称" single-line /><MiuixInput
          v-model="fEmail"
          :disabled="formBusy"
          label="邮箱（可选）"
          single-line
        />
        <PasswordField
          v-if="!editing"
          v-model="fPassword"
          :disabled="formBusy"
          label="初始密码（至少 6 位）"
          autocomplete="new-password"
        />
        <fieldset v-if="auth.can('roles.read')" class="admin-fieldset"
          ><legend>权限组</legend>
          <label v-for="role in assignableRoles" :key="role.id" class="pick"
            ><MiuixCheckbox
              :model-value="fRoles.includes(role.id)"
              :disabled="formBusy"
              :aria-label="`分配权限组 ${role.name}`"
              @update:model-value="
                (v: boolean) => {
                  fRoles = v ? [...fRoles, role.id] : fRoles.filter((id) => id !== role.id);
                }
              "
            />{{ role.name }}</label
          >
          <p v-if="!assignableRoles.length" class="muted">暂无可分配的权限组</p>
        </fieldset>
        <label v-if="auth.isSuperuser" class="pick"
          ><MiuixSwitch
            v-model="fSuper"
            :disabled="formBusy"
          />超级管理员（拥有全部管理权限）</label
        >
        <div v-if="formError" class="feedback error" role="alert">{{ formError }}</div>
      </div>
      <div class="dlg-actions"
        ><MiuixButton
          :disabled="formBusy"
          @click="
            showEditor = false;
            fPassword = '';
          "
          >取消</MiuixButton
        ><MiuixButton type="primary" :disabled="formBusy" @click="saveUser">{{
          formBusy ? "保存中…" : "保存"
        }}</MiuixButton></div
      >
    </MiuixDialog>
    <MiuixDialog
      :model-value="!!resetTarget"
      :title="`重置 ${resetTarget?.username ?? ''} 的密码`"
      @update:model-value="
        (v: boolean) => {
          if (!v && !formBusy) {
            resetTarget = null;
            resetPw = '';
          }
        }
      "
    >
      <div class="admin-form"
        ><p class="muted">保存后，该用户需要使用新密码重新登录。</p
        ><PasswordField
          v-model="resetPw"
          :disabled="formBusy"
          label="新密码（至少 6 位）"
          autocomplete="new-password"
        /><div v-if="resetErr" class="feedback error" role="alert">{{ resetErr }}</div></div
      >
      <div class="dlg-actions"
        ><MiuixButton
          :disabled="formBusy"
          @click="
            resetTarget = null;
            resetPw = '';
          "
          >取消</MiuixButton
        ><MiuixButton type="primary" :disabled="formBusy" @click="doReset">{{
          formBusy ? "重置中…" : "确认重置"
        }}</MiuixButton></div
      >
    </MiuixDialog>
  </section>
</template>

<style scoped>
.users-table {
  min-width: 800px;
}
.select-cell {
  width: 44px;
}
.account-cell {
  display: flex;
  align-items: center;
  gap: 12px;
}
.account-cell strong {
  font-weight: 600;
}
.account-avatar {
  width: 38px;
  height: 38px;
  border-radius: var(--app-shape-full);
  color: white;
  display: grid;
  place-items: center;
  flex-shrink: 0;
  font-weight: 650;
}
.account-status {
  display: flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}
.role-chip {
  display: inline-block;
  padding: 3px 8px;
  margin: 2px 4px 2px 0;
  border-radius: var(--app-shape-sm);
  background: var(--app-color-surface-high);
  color: var(--app-color-text-muted);
  font-size: 12px;
}
.pick {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  margin: 6px 12px 6px 0;
  font-size: 13px;
}
</style>
