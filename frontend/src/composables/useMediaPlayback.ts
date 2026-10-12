import { nextTick, ref } from "vue";
import type {
  api,
  MediaLibraryItem,
  MediaLegacyDoc,
  MediaProgressDto,
  MediaResolveResult,
  MediaUnit,
} from "@/api/client";

type PlaybackApi = Pick<
  typeof api,
  "mediaLibraryGet" | "mediaLibraryUnits" | "mediaResolve" | "mediaLegacyDoc" | "mediaProgressPut"
>;

/** One owner for episode requests, native events and ordered progress writes. */
export function useMediaPlayback(options: {
  api: PlaybackApi;
  libraryId: () => number;
  mediaElement: () => HTMLMediaElement | null;
  errorMessage: (error: unknown) => string;
  onComic: (id: number, unitKey: string) => void;
}) {
  const item = ref<MediaLibraryItem | null>(null);
  const units = ref<MediaUnit[]>([]);
  const loading = ref(true);
  const error = ref("");
  const resolved = ref<MediaResolveResult | null>(null);
  const legacyDoc = ref<MediaLegacyDoc | null>(null);
  const currentUnitKey = ref("");
  const positionMs = ref(0);
  const durationMs = ref(0);

  let generation = 0;
  let disposed = false;
  let active = false;
  let libraryId = options.libraryId();
  let element: HTMLMediaElement | null = null;
  let startingSeek: number | null = null;
  let legacyState: Record<string, unknown> = {};
  let saveTimer: ReturnType<typeof setTimeout> | undefined;
  let lastSavedAt = 0;
  let writes: Promise<void> = Promise.resolve();
  const progressByUnit = new Map<string, Partial<MediaProgressDto>>();
  const isCurrent = (request: number) => !disposed && generation === request;
  const milliseconds = (seconds: number) =>
    Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds * 1000)) : 0;

  function detach() {
    clearTimeout(saveTimer);
    if (element) {
      element.ontimeupdate = element.ondurationchange = element.onloadedmetadata = null;
      element.onplay = element.onpause = element.onended = null;
      element.pause();
      element = null;
    }
  }

  function persist(body: Partial<MediaProgressDto>): Promise<void> {
    const id = libraryId;
    // Snapshot before queuing: a later episode must not change this write.
    const snapshot = { ...body };
    if (body.legacyState) snapshot.legacyState = { ...body.legacyState };
    const key = snapshot.unitKey ?? currentUnitKey.value;
    progressByUnit.set(key, { ...progressByUnit.get(key), ...snapshot });
    lastSavedAt = Date.now();
    writes = writes.then(async () => {
      try {
        await options.api.mediaProgressPut(id, snapshot);
      } catch {
        /* best effort */
      }
    });
    return writes;
  }

  function saveNow(completed?: boolean): Promise<void> {
    if (!active || !item.value) return writes;
    if (element && startingSeek === null) {
      // Seeking backwards is valid progress; do not keep the previous maximum.
      positionMs.value = milliseconds(element.currentTime);
      durationMs.value = milliseconds(element.duration);
    }
    const legacy = resolved.value?.mode === "legacy";
    if (!legacy && durationMs.value <= 0) return writes;
    const unit = units.value.find((u) => u.unitKey === currentUnitKey.value);
    return persist({
      unitKey: currentUnitKey.value,
      unitIndex: unit?.index ?? 0,
      unitTitle: unit?.title ?? "",
      positionMs: positionMs.value,
      durationMs: durationMs.value,
      completed: completed ?? (durationMs.value > 0 && positionMs.value >= durationMs.value * 0.95),
      ...(legacy ? { legacyState } : {}),
    });
  }

  function bindNative(request: number) {
    element = options.mediaElement();
    const el = element;
    if (!el) return;
    const current = () => isCurrent(request) && active && element === el;
    const metadata = () => {
      if (!current()) return;
      durationMs.value = milliseconds(el.duration);
      if (startingSeek !== null && durationMs.value > 0) {
        if (startingSeek < durationMs.value) el.currentTime = startingSeek / 1000;
        startingSeek = null;
      }
    };
    el.onloadedmetadata = el.ondurationchange = metadata;
    el.ontimeupdate = () => {
      if (!current() || startingSeek !== null) return;
      positionMs.value = milliseconds(el.currentTime);
      if (Date.now() - lastSavedAt >= 5_000) void saveNow();
    };
    el.onplay = () => {
      if (!current()) return;
      clearTimeout(saveTimer);
      saveTimer = setTimeout(() => {
        if (current()) void saveNow();
      }, 800);
    };
    el.onpause = () => {
      if (current()) void saveNow();
    };
    el.onended = () => {
      if (current()) void saveNow(true);
    };
    // A cached resource can have metadata before handlers are installed.
    if (el.readyState >= 1) metadata();
  }

  async function openUnit(unitKey: string, force = false) {
    if (disposed || !item.value) return;
    if (!force && unitKey === currentUnitKey.value && (loading.value || active)) return;
    void saveNow();
    detach();
    const request = ++generation;
    active = false;
    loading.value = true;
    error.value = "";
    currentUnitKey.value = unitKey;
    resolved.value = null;
    legacyDoc.value = null;
    positionMs.value = durationMs.value = 0;
    startingSeek = null;
    legacyState = {};
    try {
      // Sources without structured episodes use their isolated legacy document.
      const res: MediaResolveResult = unitKey
        ? await options.api.mediaResolve(libraryId, unitKey)
        : { mode: "legacy", kind: item.value.mediaKind };
      if (!isCurrent(request)) return;
      let doc: MediaLegacyDoc | null = null;
      if (res.mode === "legacy") {
        doc = await options.api.mediaLegacyDoc(libraryId);
        if (!isCurrent(request)) return;
        legacyState = { ...(doc.restore || {}) };
      } else if (res.kind === "comic") {
        options.onComic(libraryId, unitKey);
        return;
      }
      const progress = progressByUnit.get(unitKey);
      if (doc && progress?.legacyState) {
        legacyState = { ...progress.legacyState };
        doc = { ...doc, restore: legacyState };
      }
      if (
        res.mode === "native" &&
        progress?.unitKey === unitKey &&
        !progress.completed &&
        (progress.positionMs ?? 0) > 0 &&
        (progress.positionMs ?? 0) < (progress.durationMs ?? 0)
      ) {
        startingSeek = progress.positionMs!;
        positionMs.value = startingSeek;
        durationMs.value = progress.durationMs!;
      }
      legacyDoc.value = doc;
      resolved.value = res;
      active = true;
      lastSavedAt = Date.now();
    } catch (e) {
      if (isCurrent(request)) error.value = options.errorMessage(e);
    } finally {
      if (isCurrent(request)) loading.value = false;
    }
    await nextTick();
    if (isCurrent(request) && resolved.value?.mode === "native") bindNative(request);
  }

  async function load(preferredUnit = "") {
    if (disposed) return;
    void saveNow();
    detach();
    active = false;
    const request = ++generation;
    libraryId = options.libraryId();
    loading.value = true;
    error.value = "";
    item.value = null;
    units.value = [];
    resolved.value = null;
    legacyDoc.value = null;
    currentUnitKey.value = "";
    progressByUnit.clear();
    try {
      const it = await options.api.mediaLibraryGet(libraryId);
      if (!isCurrent(request)) return;
      let fetchedUnits: MediaUnit[] = [];
      try {
        fetchedUnits = await options.api.mediaLibraryUnits(libraryId);
      } catch {
        /* legacy fallback */
      }
      if (!isCurrent(request)) return;
      item.value = it;
      units.value = fetchedUnits;
      if (it.progress) progressByUnit.set(it.progress.unitKey, { ...it.progress });
      const key = preferredUnit || it.progress?.unitKey || fetchedUnits[0]?.unitKey || "";
      // openUnit owns all episode changes; no watcher dispatches another request.
      loading.value = false;
      await openUnit(key);
    } catch (e) {
      if (isCurrent(request)) {
        error.value = options.errorMessage(e);
        loading.value = false;
      }
    }
  }

  function onLegacyKv(kv: Record<string, unknown>) {
    if (!active || resolved.value?.mode !== "legacy") return;
    legacyState = { ...kv };
    void persist({ unitKey: currentUnitKey.value, legacyState });
  }

  function onLegacyMedia(msg: { kind: string; s: number; d: number }) {
    if (!active || resolved.value?.mode !== "legacy") return;
    positionMs.value = milliseconds(msg.s);
    durationMs.value = milliseconds(msg.d);
    if (durationMs.value > 0) void saveNow(msg.kind === "ended" ? true : undefined);
  }

  function dispose(): Promise<void> {
    const pending = saveNow();
    disposed = true;
    generation++;
    active = false;
    detach();
    return pending;
  }

  return {
    item,
    units,
    loading,
    error,
    resolved,
    legacyDoc,
    currentUnitKey,
    positionMs,
    durationMs,
    load,
    openUnit,
    saveNow,
    onLegacyKv,
    onLegacyMedia,
    dispose,
  };
}
