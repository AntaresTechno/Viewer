<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { comicImageError } from "@/utils/comicImage";
const props = defineProps<{ url: string; page: number; eager?: boolean }>();
const emit = defineEmits<{ loaded: []; refresh: [] }>();
const failed = ref(false),
  ready = ref(false),
  attempt = ref(0);
const diagnostic = ref("");
let probe: AbortController | undefined;
watch(
  () => props.url,
  () => {
    probe?.abort();
    diagnostic.value = "";
    failed.value = ready.value = false;
    attempt.value = 0;
  },
);
async function onError() {
  failed.value = true;
  ready.value = false;
  diagnostic.value = "";
  probe?.abort();
  const current = new AbortController();
  probe = current;
  const detail = await comicImageError(props.url, current.signal);
  if (probe === current && !current.signal.aborted) diagnostic.value = detail;
}
function retry() {
  probe?.abort();
  diagnostic.value = "";
  failed.value = ready.value = false;
  attempt.value++;
}
onBeforeUnmount(() => probe?.abort());
</script>
<template>
  <div class="comic-image" :class="{ pending: !ready }">
    <img
      v-if="!failed"
      :key="`${url}:${attempt}`"
      :src="url"
      :alt="`第 ${page} 页`"
      :loading="eager ? 'eager' : 'lazy'"
      decoding="async"
      @load="
        ready = true;
        emit('loaded');
      "
      @error="onError"
    />
    <div v-if="failed" class="image-error" role="status"
      ><span>第 {{ page }} 页加载失败</span
      ><p v-if="diagnostic" class="image-diagnostic">{{ diagnostic }}</p
      ><button class="reading-button" @click="retry">重试图片</button
      ><button class="reading-button" @click="emit('refresh')">重新获取章节</button></div
    >
    <span v-else-if="!ready" class="image-placeholder">正在加载第 {{ page }} 页</span>
  </div>
</template>
<style scoped>
.comic-image {
  position: relative;
  width: 100%;
  min-width: 0;
}
.comic-image.pending {
  min-height: 40vh;
  background: var(--read-panel);
}
img {
  display: block;
  width: 100%;
  height: auto;
}
.image-placeholder,
.image-error {
  position: absolute;
  inset: 0;
  display: flex;
  gap: 12px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: var(--read-muted);
  font-size: 13px;
}
.image-diagnostic {
  max-width: 320px;
  margin: 0;
  padding: 0 16px;
  text-align: center;
  font-size: 12px;
  line-height: 1.7;
}
</style>
