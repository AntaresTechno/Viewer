<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { MiuixButton, MiuixProgressIndicator } from "miuix-vue";
import { api, errMsg } from "@/api/client";
import { useMediaPlayback } from "@/composables/useMediaPlayback";
import LegacyMediaFrame from "@/components/media/LegacyMediaFrame.vue";
import { mediaStreamController } from "@/utils/mediaStream";

const props = defineProps<{ id: string }>();
const videoEl = ref<HTMLVideoElement | null>(null);
const audioEl = ref<HTMLAudioElement | null>(null);
const playback = useMediaPlayback({
  api,
  libraryId: () => Number(props.id),
  mediaElement: () => videoEl.value || audioEl.value,
  errorMessage: errMsg,
  onComic: (id, unitKey) => {
    location.href = `/media/comic-read/${id}?unit=${encodeURIComponent(unitKey)}`;
  },
});
const {
  item,
  units,
  loading,
  error,
  resolved,
  legacyDoc,
  currentUnitKey,
  openUnit,
  saveNow,
  onLegacyKv,
  onLegacyMedia,
} = playback;
const mode = computed(() => resolved.value?.mode ?? "native");
const streamController = mediaStreamController();
const streamError = ref("");
watch(
  [resolved, videoEl, audioEl],
  () => {
    streamController.destroy();
    streamError.value = "";
    const res = resolved.value;
    const el = videoEl.value || audioEl.value;
    if (res?.mode === "native" && el && res.streams?.[0]?.url) {
      const stream = res.streams[0];
      void streamController.connect(el, stream.url, stream.mime || "", (message) => {
        streamError.value = message;
      });
    }
  },
  { flush: "post" },
);
const currentUnitIndex = computed(() =>
  units.value.findIndex((u) => u.unitKey === currentUnitKey.value),
);
const hasPrev = computed(() => currentUnitIndex.value > 0);
const hasNext = computed(
  () => currentUnitIndex.value >= 0 && currentUnitIndex.value < units.value.length - 1,
);
const currentUnitTitle = computed(
  () =>
    units.value[currentUnitIndex.value]?.title ||
    (currentUnitIndex.value >= 0 ? `第 ${currentUnitIndex.value + 1} 集` : ""),
);

function routeUnit() {
  return new URLSearchParams(location.search).get("unit") || "";
}
function saveOnUnload() {
  void saveNow();
}
function onVisible() {
  if (document.visibilityState === "hidden") void saveNow();
}
onMounted(() => {
  window.addEventListener("pagehide", saveOnUnload);
  document.addEventListener("visibilitychange", onVisible);
  void playback.load(routeUnit());
});
watch(
  () => props.id,
  () => {
    void playback.load(routeUnit());
  },
);
onBeforeUnmount(() => {
  streamController.destroy();
  window.removeEventListener("pagehide", saveOnUnload);
  document.removeEventListener("visibilitychange", onVisible);
  void playback.dispose();
});

function pickUnit(offset: number) {
  const target = units.value[currentUnitIndex.value + offset];
  if (target) void openUnit(target.unitKey);
}
function posterUrl(): string {
  const res = resolved.value;
  return res?.mode === "native" ? res.posterUrl || "" : "";
}
</script>

<template>
  <div class="player-page">
    <div v-if="loading" class="center"><MiuixProgressIndicator /></div>
    <div v-else-if="error" class="center err">{{ error }}</div>
    <template v-else-if="item">
      <!-- 顶部信息条 -->
      <div class="player-top">
        <div class="pt-title">
          <span class="pt-kind">{{ item.mediaKind === "audio" ? "音频" : "视频" }}</span>
          <span class="pt-name">{{ item.title }}</span>
          <span v-if="currentUnitTitle" class="pt-unit">{{ currentUnitTitle }}</span>
        </div>
        <div class="pt-ops">
          <MiuixButton variant="text" :disabled="!hasPrev" @click="pickUnit(-1)"
            >上一集</MiuixButton
          >
          <MiuixButton variant="text" :disabled="!hasNext" @click="pickUnit(1)">下一集</MiuixButton>
        </div>
      </div>

      <!-- 原声播放器 -->
      <div v-if="mode === 'native' && resolved && resolved.mode === 'native'" class="native-wrap">
        <video
          v-if="item.mediaKind !== 'audio'"
          ref="videoEl"
          class="video-el"
          :poster="posterUrl()"
          controls
          playsinline
          autoplay
        ></video>
        <audio v-else ref="audioEl" class="audio-el" controls autoplay></audio>
        <p v-if="resolved.warning" class="warn-line">{{ resolved.warning }}</p>
        <p v-if="streamError" class="warn-line" role="status">{{ streamError }}</p>
        <MiuixButton
          v-if="streamError || resolved.warning"
          variant="text"
          @click="openUnit(currentUnitKey, true)"
          >重新加载</MiuixButton
        >
      </div>

      <!-- 兼容播放器 -->
      <div v-else-if="mode === 'legacy' && legacyDoc" class="legacy-wrap">
        <LegacyMediaFrame
          :key="`${item.id}-${currentUnitKey}`"
          :html="legacyDoc.html"
          :iframe-key="legacyDoc.iframeKey"
          :restore="legacyDoc.restore"
          @kvchange="onLegacyKv"
          @media="onLegacyMedia"
        />
        <p v-if="legacyDoc.warning" class="warn-line">{{ legacyDoc.warning }}</p>
      </div>

      <!-- 分集列表 -->
      <div v-if="units.length" class="ep-row">
        <button
          v-for="u in units"
          :key="u.unitKey"
          type="button"
          class="ep-chip"
          :class="{ active: u.unitKey === currentUnitKey }"
          @click="openUnit(u.unitKey)"
        >
          {{ u.title || `第 ${u.index + 1} 集` }}
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.player-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.player-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.pt-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}
.pt-kind {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 999px;
  background: rgba(246, 168, 168, 0.35);
  color: #b91c1c;
}
.pt-name {
  font-weight: 700;
  font-size: 17px;
}
.pt-unit {
  color: var(--app-color-text-muted, #777);
  font-size: 13.5px;
}
.pt-ops {
  display: flex;
  gap: 4px;
}
.native-wrap {
  background: #000;
  border-radius: var(--app-shape-lg, 16px);
  overflow: hidden;
}
.video-el {
  width: 100%;
  max-height: 66vh;
  aspect-ratio: 16/9;
  background: #000;
  display: block;
}
.audio-el {
  width: 100%;
}
.warn-line {
  padding: 8px 12px;
  font-size: 12.5px;
  color: var(--app-color-text-muted, #888);
}
.legacy-wrap {
  height: 72vh;
  border-radius: var(--app-shape-lg, 16px);
  overflow: hidden;
}
.ep-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ep-chip {
  padding: 6px 12px;
  border-radius: var(--app-shape-full, 999px);
  border: 1px solid var(--app-color-outline-variant, #e0e0e0);
  background: var(--app-color-surface-2, #fff);
  cursor: pointer;
  font-size: 13px;
}
.ep-chip.active {
  background: var(--app-color-primary, #6750a4);
  color: #fff;
  border-color: transparent;
}
</style>
