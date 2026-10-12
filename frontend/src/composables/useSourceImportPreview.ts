import { computed, ref } from "vue";
import type { SourceImportPreview } from "@/api/client";

export function useSourceImportPreview() {
  const preview = ref<SourceImportPreview | null>(null);
  const selected = ref<number[]>([]);
  let version = 0;
  const selectedSources = computed(() => {
    const indices = new Set(selected.value);
    return (preview.value?.items ?? [])
      .filter((item) => item.selectable && indices.has(item.index))
      .map((item) => item.source);
  });
  function invalidate() {
    version++;
    preview.value = null;
    selected.value = [];
  }
  async function load(loader: () => Promise<SourceImportPreview>) {
    invalidate();
    const current = version;
    let value: SourceImportPreview;
    try {
      value = await loader();
    } catch (error) {
      if (current !== version) return;
      throw error;
    }
    if (current !== version) return;
    preview.value = value;
    selected.value = value.items.filter((item) => item.selectable).map((item) => item.index);
  }
  return { preview, selected, selectedSources, invalidate, load };
}
