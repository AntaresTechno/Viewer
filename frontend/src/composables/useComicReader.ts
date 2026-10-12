import { computed, ref } from "vue";
import type {
  api,
  MediaLibraryItem,
  MediaUnit,
  MediaProgressDto,
  MediaLegacyDoc,
} from "@/api/client";
import { positionIsNewer } from "../utils/reading";

type ComicApi = Pick<
  typeof api,
  "mediaLibraryGet" | "mediaLibraryUnits" | "mediaResolve" | "mediaLegacyDoc" | "mediaProgressPut"
>;
type ComicPosition = { pageIndex: number; pageCount: number; updatedAt: string };

/** Chapter request ownership and ordered progress writes, shared by every comic source. */
export function useComicReader(options: {
  api: ComicApi;
  libraryId: () => number;
  errorMessage: (error: unknown) => string;
  readPosition?: (id: number, key: string) => ComicPosition | null;
  readLatestPosition?: (id: number) => { unitKey: string; updatedAt: string } | null;
  writePosition?: (id: number, key: string, position: ComicPosition) => void;
}) {
  const item = ref<MediaLibraryItem | null>(null),
    units = ref<MediaUnit[]>([]);
  const loading = ref(true),
    error = ref(""),
    warning = ref("");
  const images = ref<{ url: string }[]>([]),
    pageIndex = ref(0),
    currentUnitKey = ref("");
  const legacyDoc = ref<MediaLegacyDoc | null>(null),
    direction = ref("ltr");
  const syncState = ref<"saved" | "saving" | "local">("saved");
  const unitIndex = computed(() =>
    units.value.findIndex((u) => u.unitKey === currentUnitKey.value),
  );
  let id = options.libraryId(),
    generation = 0,
    active = false,
    disposed = false;
  let writes = Promise.resolve(),
    saveTimer: ReturnType<typeof setTimeout> | undefined;
  const positions = new Map<string, ComicPosition>();

  function saveNow(): Promise<void> {
    clearTimeout(saveTimer);
    if (!active || !item.value || (!images.value.length && !legacyDoc.value)) return writes;
    const key = currentUnitKey.value,
      libraryId = id;
    const unit = units.value[unitIndex.value];
    const position = {
      pageIndex: pageIndex.value,
      pageCount: images.value.length,
      updatedAt: new Date().toISOString(),
    };
    const snapshot: Partial<MediaProgressDto> = {
      unitKey: key,
      unitIndex: unit?.index ?? 0,
      unitTitle: unit?.title ?? "",
      pageIndex: position.pageIndex,
      pageCount: position.pageCount,
      completed: images.value.length > 0 && pageIndex.value === images.value.length - 1,
      ...(legacyDoc.value ? { legacyState: legacyDoc.value.restore } : {}),
    };
    positions.set(key, position);
    options.writePosition?.(libraryId, key, position);
    syncState.value = "saving";
    writes = writes.then(async () => {
      try {
        await options.api.mediaProgressPut(libraryId, snapshot);
        if (libraryId === id && key === currentUnitKey.value) syncState.value = "saved";
      } catch {
        if (libraryId === id && key === currentUnitKey.value) syncState.value = "local";
      }
    });
    return writes;
  }
  function setPage(index: number) {
    if (!images.value.length || loading.value || !Number.isFinite(index)) return;
    pageIndex.value = Math.max(0, Math.min(images.value.length - 1, Math.trunc(index)));
    const position = {
      pageIndex: pageIndex.value,
      pageCount: images.value.length,
      updatedAt: new Date().toISOString(),
    };
    positions.set(currentUnitKey.value, position);
    options.writePosition?.(id, currentUnitKey.value, position);
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      void saveNow();
    }, 600);
  }
  async function openUnit(key: string, force = false) {
    if (
      disposed ||
      !item.value ||
      (!force && currentUnitKey.value === key && (active || loading.value))
    )
      return;
    void saveNow();
    active = false;
    const request = ++generation,
      libraryId = id;
    loading.value = true;
    error.value = warning.value = "";
    currentUnitKey.value = key;
    images.value = [];
    legacyDoc.value = null;
    pageIndex.value = 0;
    try {
      const result = key
        ? await options.api.mediaResolve(libraryId, key)
        : { mode: "legacy" as const, kind: "comic" as const };
      if (disposed || request !== generation) return;
      if (result.mode === "legacy") {
        const doc = await options.api.mediaLegacyDoc(libraryId);
        if (disposed || request !== generation) return;
        legacyDoc.value = doc;
      } else {
        images.value = result.images || [];
        warning.value = result.warning || (!images.value.length ? "这一章没有解析到可读图片" : "");
        direction.value = result.readingDirection === "rtl" ? "rtl" : "ltr";
        const remembered = positions.get(key),
          local = options.readPosition?.(libraryId, key);
        const position =
          local && (!remembered || positionIsNewer(local.updatedAt, remembered.updatedAt))
            ? local
            : remembered;
        const page = Number(position?.pageIndex);
        pageIndex.value = Math.min(
          Math.max(0, Number.isFinite(page) ? Math.trunc(page) : 0),
          Math.max(0, images.value.length - 1),
        );
      }
      active = true;
    } catch (e) {
      if (!disposed && request === generation) error.value = options.errorMessage(e);
    } finally {
      if (!disposed && request === generation) loading.value = false;
    }
  }
  async function load(preferred = "") {
    if (disposed) return;
    void saveNow();
    active = false;
    const request = ++generation;
    id = options.libraryId();
    loading.value = true;
    error.value = "";
    item.value = null;
    units.value = [];
    images.value = [];
    legacyDoc.value = null;
    currentUnitKey.value = "";
    positions.clear();
    try {
      const found = await options.api.mediaLibraryGet(id);
      if (disposed || request !== generation) return;
      const catalog = await options.api.mediaLibraryUnits(id);
      if (disposed || request !== generation) return;
      item.value = found;
      units.value = catalog;
      if (found.progress)
        positions.set(found.progress.unitKey, {
          pageIndex: found.progress.pageIndex,
          pageCount: found.progress.pageCount,
          updatedAt: found.progress.updatedAt || "",
        });
      const latest = options.readLatestPosition?.(id);
      const localKey =
        latest && positionIsNewer(latest.updatedAt, found.progress?.updatedAt)
          ? latest.unitKey
          : "";
      const wanted = preferred || localKey || found.progress?.unitKey || catalog[0]?.unitKey || "";
      const key = catalog.some((u) => u.unitKey === wanted) ? wanted : catalog[0]?.unitKey || "";
      loading.value = false;
      await openUnit(key, true);
    } catch (e) {
      if (!disposed && request === generation) {
        error.value = options.errorMessage(e);
        loading.value = false;
      }
    }
  }
  function changeChapter(delta: number) {
    const unit = units.value[unitIndex.value + delta];
    if (unit) return openUnit(unit.unitKey);
  }
  function setLegacyState(state: Record<string, unknown>) {
    if (legacyDoc.value) {
      legacyDoc.value.restore = state;
      void saveNow();
    }
  }
  function dispose() {
    const pending = saveNow();
    disposed = true;
    generation++;
    active = false;
    clearTimeout(saveTimer);
    return pending;
  }
  return {
    item,
    units,
    loading,
    error,
    warning,
    images,
    pageIndex,
    currentUnitKey,
    legacyDoc,
    direction,
    syncState,
    unitIndex,
    load,
    openUnit,
    setPage,
    changeChapter,
    saveNow,
    setLegacyState,
    dispose,
  };
}
