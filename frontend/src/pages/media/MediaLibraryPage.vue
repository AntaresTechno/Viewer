<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { MiuixButton, MiuixDialog, MiuixProgressIndicator } from "miuix-vue";
import { api, errMsg } from "@/api/client";
import type { MediaKind, MediaLibraryItem } from "@/api/client";
import MediaCoverCard from "@/components/media/MediaCoverCard.vue";
import { useRequestGate } from "@/composables/useRequestGate";

const props = defineProps<{ kind: string }>();
const router = useRouter();
const route = useRoute();

const ACTIVE: MediaKind[] = ["comic", "audio", "video"];
const kind = computed<MediaKind>(() =>
  ACTIVE.includes(props.kind as MediaKind) ? (props.kind as MediaKind) : "video",
);
const request = useRequestGate();

const items = ref<MediaLibraryItem[]>([]);
const loading = ref(true);
const error = ref("");
const sort = computed<"added" | "updated" | "viewed">(() =>
  route.query.sort === "viewed" || route.query.sort === "updated" ? route.query.sort : "added",
);
const order = computed<"desc" | "asc">(() => (route.query.order === "asc" ? "asc" : "desc"));

const SORTS: { key: "added" | "updated" | "viewed"; label: string }[] = [
  { key: "added", label: "加入时间" },
  { key: "updated", label: "最近更新" },
  { key: "viewed", label: "最后阅读" },
];

watch([kind, sort, order], () => void load(), { immediate: true });

function setSort(value: string) {
  void router.replace({ query: { ...route.query, sort: value } });
}
function toggleOrder() {
  void router.replace({ query: { ...route.query, order: order.value === "asc" ? "desc" : "asc" } });
}

const KIND_LABEL: Record<MediaKind, string> = { comic: "漫画", audio: "音频", video: "视频" };

async function load() {
  const isCurrent = request.start();
  loading.value = true;
  error.value = "";
  items.value = [];
  try {
    const result = await api.mediaLibrary({
      kind: kind.value,
      sort: sort.value,
      order: order.value,
    });
    if (isCurrent()) items.value = result;
  } catch (e) {
    if (isCurrent()) error.value = errMsg(e);
  } finally {
    if (isCurrent()) loading.value = false;
  }
}

const delTarget = ref<MediaLibraryItem | null>(null);
const notice = ref("");
const removing = ref(false);
async function doRemove() {
  const t = delTarget.value;
  if (!t || removing.value) return;
  removing.value = true;
  try {
    await api.mediaLibraryDelete(t.id);
    delTarget.value = null;
    await load();
  } catch (e) {
    notice.value = errMsg(e);
    delTarget.value = null;
  } finally {
    removing.value = false;
  }
}

function open(it: MediaLibraryItem) {
  if (it.mediaKind === "comic") router.push(`/media/comic-read/${it.id}`);
  else router.push(`/media/play/${it.id}`);
}
function detail(it: MediaLibraryItem) {
  router.push(`/media/detail/${it.id}`);
}
function tagSwitch(k: string) {
  router.push({ path: `/media/${k}`, query: route.query });
}
</script>

<template>
  <div class="media-lib">
    <div class="page-head">
      <div>
        <h2 class="page-title">{{ KIND_LABEL[kind] }}</h2>
        <p v-if="items.length" class="page-sub">{{ items.length }} 部 · 点击封面继续</p>
      </div>
      <MiuixButton @click="$router.push({ path: '/explore', query: { tab: 'media', kind } })"
        >去发现添加</MiuixButton
      >
    </div>

    <div class="sort-row">
      <div class="sort-keys" role="tablist" aria-label="分类">
        <button
          v-for="k in ACTIVE"
          :key="k"
          type="button"
          role="tab"
          :aria-selected="kind === k"
          class="chip small sort-chip"
          :class="{ selected: kind === k }"
          @click="tagSwitch(k)"
          >{{ KIND_LABEL[k] }}</button
        >
      </div>
      <div class="sort-keys right">
        <button
          v-for="s in SORTS"
          :key="s.key"
          type="button"
          class="chip small sort-chip"
          :class="{ selected: sort === s.key }"
          :aria-pressed="sort === s.key"
          @click="setSort(s.key)"
          >{{ s.label }}</button
        >
        <button type="button" class="chip small sort-chip dir-chip" @click="toggleOrder">
          {{ order === "asc" ? "正序" : "倒序" }}
        </button>
      </div>
    </div>

    <div v-if="loading" class="center"><MiuixProgressIndicator /></div>
    <div v-else-if="error" class="center err" role="alert"
      ><p>{{ error }}</p
      ><MiuixButton @click="load">重试</MiuixButton></div
    >
    <div v-else-if="!items.length" class="empty-state">
      <span class="es-title">这里还没有{{ KIND_LABEL[kind] }}</span>
      <span>去「发现 → 媒体」浏览并收藏 {{ KIND_LABEL[kind] }}。</span>
      <span class="es-act"
        ><MiuixButton @click="$router.push({ path: '/explore', query: { tab: 'media', kind } })"
          >去发现</MiuixButton
        ></span
      >
    </div>
    <div v-else class="cover-grid">
      <MediaCoverCard
        v-for="it in items"
        :key="it.id"
        :item="it"
        mode="library"
        @open="open(it)"
        @read="open(it)"
        @detail="detail(it)"
        @remove="delTarget = it"
      />
    </div>

    <MiuixDialog
      :model-value="!!delTarget"
      title="移出媒体库？"
      @update:model-value="
        (v: boolean) => {
          if (!v && !removing) delTarget = null;
        }
      "
    >
      <div class="dlg"
        ><p class="dlg-text"
          >将把<b>《{{ delTarget?.title }}》</b>从媒体库移出，阅览进度不再保留。</p
        ></div
      >
      <div class="dlg-actions">
        <MiuixButton :disabled="removing" @click="delTarget = null">取消</MiuixButton>
        <MiuixButton class="del-btn" :disabled="removing" @click="doRemove">{{
          removing ? "移出中…" : "移出"
        }}</MiuixButton>
      </div>
    </MiuixDialog>
    <MiuixDialog
      :model-value="!!notice"
      title="提示"
      @update:model-value="
        (v: boolean) => {
          if (!v) notice = '';
        }
      "
    >
      <div class="dlg"
        ><p class="dlg-text">{{ notice }}</p></div
      >
      <div class="dlg-actions"
        ><MiuixButton type="primary" @click="notice = ''">我知道了</MiuixButton></div
      >
    </MiuixDialog>
  </div>
</template>

<style scoped>
.sort-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: -6px 0 16px;
}
.sort-keys {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.sort-keys.right {
  margin-left: auto;
}
.sort-chip {
  padding: 5px 13px;
  font-size: 12px;
}
</style>
