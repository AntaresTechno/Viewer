<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import {
  MiuixButton,
  MiuixCard,
  MiuixCheckbox,
  MiuixDialog,
  MiuixInput,
  MiuixText,
} from "miuix-vue";
import { api, errMsg } from "@/api/client";
import type { PermissionCatalog, RoleItem } from "@/api/client";
import { showAlert, showConfirm } from "@/services/appDialog";
import BatchActionBar from "@/components/admin/BatchActionBar.vue";
import { useAuth } from "@/stores/auth";
import { useRequestGate } from "@/composables/useRequestGate";
import { hasPermission, selectPermissions } from "@/utils/permissions";

const auth = useAuth();
const gate = useRequestGate();
const saving = ref(false);
const keyword = ref("");
const permissionSearch = ref("");
const readonly = ref(false);
const visibleRoles = computed(() =>
  roles.value.filter((role) =>
    `${role.name} ${role.description}`.toLowerCase().includes(keyword.value.trim().toLowerCase()),
  ),
);
function manageable(role: RoleItem) {
  return (
    !role.is_system &&
    auth.can("roles.manage") &&
    (auth.isSuperuser ||
      role.permissions.every((key) => hasPermission(auth.user?.permissions ?? [], key)))
  );
}

const roles = ref<RoleItem[]>([]);
const catalog = ref<PermissionCatalog | null>(null);
const loading = ref(true);
const error = ref("");
const selectedIds = ref<number[]>([]);
const batchBusy = ref(false);

/* editor state */
const showEditor = ref(false);
const editingId = ref<number | null>(null); // null = create
const fName = ref("");
const fDesc = ref("");
const fPerms = ref<string[]>([]);
const formErr = ref("");

async function load() {
  const current = gate.start();
  loading.value = true;
  error.value = "";
  try {
    const [r, c] = await Promise.all([
      api.rolesList(),
      auth.can("roles.catalog") ? api.permCatalog() : Promise.resolve(null),
    ]);
    if (!current()) return;
    roles.value = r.items;
    catalog.value = c;
    const known = new Set(roles.value.map((role) => role.id));
    selectedIds.value = selectedIds.value.filter((id) => known.has(id));
  } catch (e) {
    if (current()) error.value = errMsg(e);
  } finally {
    if (current()) loading.value = false;
  }
}
onMounted(load);

const groups = computed(() =>
  Object.entries(catalog.value?.grouped ?? {})
    .map(([ns, items]) => ({
      ns,
      items: items.filter(
        (item) =>
          (readonly.value ||
            auth.isSuperuser ||
            hasPermission(auth.user?.permissions ?? [], item.key)) &&
          `${item.key} ${item.title}`
            .toLowerCase()
            .includes(permissionSearch.value.trim().toLowerCase()),
      ),
    }))
    .filter((group) => group.items.length),
);

function openCreate() {
  readonly.value = false;
  permissionSearch.value = "";
  editingId.value = null;
  fName.value = "";
  fDesc.value = "";
  fPerms.value = [];
  formErr.value = "";
  showEditor.value = true;
}

function openEdit(r: RoleItem) {
  readonly.value = !manageable(r) || !auth.can("roles.catalog");
  permissionSearch.value = "";
  editingId.value = r.id;
  fName.value = r.name;
  fDesc.value = r.description;
  fPerms.value = [...r.permissions];
  formErr.value = "";
  showEditor.value = true;
}

function togglePerm(key: string, on: boolean) {
  fPerms.value = selectPermissions(
    fPerms.value,
    [key],
    on,
    catalog.value?.items.map((item) => item.key) ?? [],
  );
}

function groupAllOn(ns: string) {
  return (groups.value.find((group) => group.ns === ns)?.items ?? []).every((i) => hasPerm(i.key));
}
function hasPerm(key: string) {
  return hasPermission(fPerms.value, key);
}
function toggleGroup(ns: string, on: boolean) {
  const keys = (groups.value.find((group) => group.ns === ns)?.items ?? []).map((item) => item.key);
  fPerms.value = selectPermissions(
    fPerms.value,
    keys,
    on,
    catalog.value?.items.map((item) => item.key) ?? [],
  );
}
function groupPartial(ns: string) {
  const items = groups.value.find((group) => group.ns === ns)?.items ?? [];
  return items.some((item) => hasPerm(item.key)) && !groupAllOn(ns);
}

async function save() {
  if (saving.value || readonly.value) return;
  formErr.value = "";
  if (!fName.value.trim()) {
    formErr.value = "名称不能为空";
    return;
  }
  saving.value = true;
  try {
    const body = {
      name: fName.value.trim(),
      description: fDesc.value,
      permissions: [...fPerms.value],
    };
    if (editingId.value === null) await api.roleCreate(body);
    else await api.roleUpdate(editingId.value, body);
    showEditor.value = false;
    await auth.refreshMe();
    await load();
  } catch (e) {
    formErr.value = errMsg(e);
  } finally {
    saving.value = false;
  }
}

async function remove(r: RoleItem) {
  if (batchBusy.value || saving.value || loading.value) return;
  if (
    !(await showConfirm(`删除权限组 ${r.name}？`, {
      title: "删除权限组",
      confirmText: "删除",
      danger: true,
    }))
  )
    return;
  batchBusy.value = true;
  try {
    await api.roleDelete(r.id);
    await auth.refreshMe();
    await load();
  } catch (e) {
    await showAlert(errMsg(e));
  } finally {
    batchBusy.value = false;
  }
}

const manageableIds = computed(() => visibleRoles.value.filter(manageable).map((role) => role.id));
const allManageableSelected = computed(
  () =>
    manageableIds.value.length > 0 &&
    manageableIds.value.every((id) => selectedIds.value.includes(id)),
);

function toggleSelected(id: number) {
  selectedIds.value = selectedIds.value.includes(id)
    ? selectedIds.value.filter((value) => value !== id)
    : [...selectedIds.value, id];
}

function toggleAllManageable() {
  selectedIds.value = allManageableSelected.value ? [] : [...manageableIds.value];
}

async function batchDelete() {
  const ids = selectedIds.value.filter((id) => manageableIds.value.includes(id));
  if (!ids.length || batchBusy.value) return;
  if (
    !(await showConfirm(`删除选中的 ${ids.length} 个权限组？关联用户将解除这些权限组。`, {
      title: "批量删除权限组",
      confirmText: "删除",
      danger: true,
    }))
  )
    return;
  batchBusy.value = true;
  try {
    await api.rolesDelete(ids);
    selectedIds.value = [];
    await auth.refreshMe();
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
      <div>
        <h2 class="page-title">权限组</h2>
        <p class="page-sub">按职责分配权限，系统权限组保持只读</p>
      </div>
      <MiuixButton
        v-if="auth.can('roles.manage') && auth.can('roles.catalog')"
        type="primary"
        :disabled="loading || saving || batchBusy"
        @click="openCreate"
        >新建权限组</MiuixButton
      >
    </div>
    <div class="admin-toolbar">
      <input
        v-model="keyword"
        class="control-input search-input"
        aria-label="搜索权限组"
        placeholder="搜索权限组名称或描述"
        @input="selectedIds = []"
      /><span class="muted">{{ roles.length }} 个权限组</span>
    </div>
    <div v-if="error" class="feedback error" role="alert">
      {{ error }} <button class="linkbtn" @click="load">重试</button>
    </div>

    <BatchActionBar
      v-if="auth.can('roles.manage')"
      :selected-count="selectedIds.length"
      :total-count="manageableIds.length"
      :all-selected="allManageableSelected"
      :busy="batchBusy || saving || loading"
      :show-enable="false"
      :show-disable="false"
      @toggle-all="toggleAllManageable"
      @clear="selectedIds = []"
      @delete="batchDelete"
    />

    <div class="role-grid" :aria-busy="loading">
      <MiuixCard v-for="r in visibleRoles" :key="r.id" class="role-card" :show-indication="false">
        <div class="role-head">
          <MiuixCheckbox
            :model-value="selectedIds.includes(r.id)"
            v-if="auth.can('roles.manage')"
            :disabled="!manageable(r) || batchBusy || saving || loading"
            :aria-label="`选择权限组 ${r.name}`"
            @update:model-value="toggleSelected(r.id)"
          />
          <MiuixText type="title3">{{ r.name }}</MiuixText>
          <span v-if="r.is_system" class="sys-tag">系统</span>
        </div>
        <p class="desc">{{ r.description || "（无描述）" }}</p>
        <div class="meta">
          {{ r.permissions.includes("*") ? "全部权限 *" : `${r.permissions.length} 项权限` }}
          · {{ r.users_count ?? 0 }} 个用户
        </div>
        <div class="ops">
          <MiuixButton :disabled="batchBusy || saving || loading" @click="openEdit(r)">{{
            manageable(r) && auth.can("roles.catalog") ? "编辑" : "查看权限"
          }}</MiuixButton>
          <MiuixButton
            v-if="manageable(r)"
            :disabled="batchBusy || saving || loading"
            @click="remove(r)"
            >删除</MiuixButton
          >
        </div>
      </MiuixCard>
    </div>

    <MiuixDialog
      :model-value="showEditor"
      :title="editingId === null ? '新建权限组' : `${readonly ? '查看' : '编辑'}：${fName}`"
      @update:model-value="
        (v: boolean) => {
          if (!v && !saving) showEditor = false;
        }
      "
    >
      <div class="dlg">
        <div class="row2">
          <MiuixInput v-model="fName" :disabled="readonly || saving" label="名称" single-line />
          <MiuixInput v-model="fDesc" :disabled="readonly || saving" label="描述" single-line />
        </div>
        <div class="admin-toolbar">
          <input
            v-model="permissionSearch"
            class="control-input search-input"
            aria-label="搜索权限"
            placeholder="搜索权限名称"
          /><span class="muted">已选 {{ fPerms.includes("*") ? "全部" : fPerms.length }} 项</span>
        </div>
        <p v-if="!catalog" class="muted">{{ fPerms.join("、") || "暂无权限" }}</p>
        <div class="perm-scroll">
          <fieldset v-for="g in groups" :key="g.ns" class="perm-group">
            <legend>
              <label class="g-all">
                <input
                  type="checkbox"
                  :checked="groupAllOn(g.ns)"
                  :indeterminate="groupPartial(g.ns)"
                  :disabled="readonly || saving"
                  @change="toggleGroup(g.ns, ($event.target as HTMLInputElement).checked)"
                />
                {{ g.ns }}
              </label>
            </legend>
            <label v-for="it in g.items" :key="it.key" class="perm-item">
              <MiuixCheckbox
                :model-value="hasPerm(it.key)"
                :aria-label="it.title"
                :disabled="readonly || saving"
                @update:model-value="(v: boolean) => togglePerm(it.key, v)"
              />
              <span class="pt">{{ it.title }}</span>
            </label>
          </fieldset>
        </div>
        <div v-if="auth.isSuperuser || fPerms.includes('*')" class="wild-row">
          <MiuixCheckbox
            :model-value="fPerms.includes('*')"
            aria-label="全部权限"
            :disabled="readonly || saving"
            @update:model-value="
              (v: boolean) => {
                fPerms = v ? ['*'] : [];
              }
            "
          />
          超级权限（*，拥有一切权限）
        </div>
        <div v-if="formErr" class="feedback error" role="alert">{{ formErr }}</div>
      </div>
      <div class="dlg-actions">
        <MiuixButton :disabled="saving" @click="showEditor = false">{{
          readonly ? "关闭" : "取消"
        }}</MiuixButton>
        <MiuixButton v-if="!readonly" type="primary" :disabled="saving" @click="save">{{
          saving ? "保存中…" : "保存"
        }}</MiuixButton>
      </div>
    </MiuixDialog>

    <div v-if="loading" class="admin-empty" role="status">加载中…</div>
    <div v-else-if="!visibleRoles.length && !error" class="admin-empty">没有符合条件的权限组</div>
  </section>
</template>

<style scoped>
.role-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 14px;
}
.role-card {
  --app-card-pad: 22px;
}
.role-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.sys-tag {
  background: var(--m-color-tertiary-container);
  color: var(--m-color-on-tertiary-container);
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 11px;
}
.desc {
  color: var(--m-color-on-surface-secondary);
  font-size: 13px;
  margin: 8px 0;
  min-height: 18px;
}
.meta {
  font-size: 12px;
  color: var(--m-color-on-background-variant);
  margin-bottom: 12px;
}
.ops {
  display: flex;
  gap: 8px;
}
.dlg {
  width: 560px;
  max-width: 80vw;
}
.dlg > * + * {
  margin-top: 14px;
}
@media (max-width: 560px) {
  .row2 {
    grid-template-columns: 1fr;
  }
  .role-grid {
    grid-template-columns: 1fr;
  }
}
.row2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.perm-scroll {
  max-height: 320px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 4px;
}
.perm-group {
  border: 1px solid var(--m-color-outline);
  border-radius: 12px;
  padding: 8px 10px;
  margin: 0;
}
.perm-group legend {
  font-size: 13px;
  font-weight: 600;
  padding: 0 6px;
}
.g-all {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}
.perm-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 4px;
  cursor: pointer;
  border-radius: 8px;
  font-size: 13px;
}
.perm-item:hover {
  background: var(--m-color-surface-container-high);
}
.pk {
  font-family: Consolas, monospace;
  color: var(--m-color-primary);
  min-width: 150px;
}
.pt {
  color: var(--m-color-on-surface-secondary);
}
.wild-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}
</style>
