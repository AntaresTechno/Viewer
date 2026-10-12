/** Browser-local preferences and positions; unavailable storage never blocks reading. */
export function readStored<T>(key: string, fallback: T): T {
  try {
    const value = localStorage.getItem(key);
    return value === null ? fallback : (JSON.parse(value) as T);
  } catch {
    return fallback;
  }
}
export function writeStored(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private browsing / quota */
  }
}
export function clamp(value: unknown, min: number, max: number, fallback: number): number {
  const n = Number(value);
  return value === null || value === undefined || !Number.isFinite(n)
    ? fallback
    : Math.min(max, Math.max(min, n));
}
export type ReadingTheme = "paper" | "white" | "sage" | "night";
export const READING_THEMES: { value: ReadingTheme; label: string; color: string }[] = [
  { value: "paper", label: "纸页", color: "#f5f0e6" },
  { value: "white", label: "明亮", color: "#fafafa" },
  { value: "sage", label: "护眼", color: "#e5ede3" },
  { value: "night", label: "夜读", color: "#171b20" },
];
export function readingTheme(value: unknown, fallback: ReadingTheme = "paper"): ReadingTheme {
  return READING_THEMES.some((t) => t.value === value) ? (value as ReadingTheme) : fallback;
}
export function positionIsNewer(local: string, cloud: string | null | undefined): boolean {
  // SQLite may return a UTC timestamp without its timezone suffix.
  const timestamp = (value: string) =>
    typeof value === "string"
      ? Date.parse(
          value.includes("T") && !/(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ? `${value}Z` : value,
        )
      : NaN;
  const a = timestamp(local),
    b = timestamp(cloud || "");
  return Number.isFinite(a) && (!Number.isFinite(b) || a >= b);
}
export function isTyping(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    !!target.closest("input, textarea, select, button, a, [contenteditable='true']")
  );
}
export function highlightText(text: string, query: string): { text: string; match: boolean }[] {
  if (!query.trim()) return [{ text, match: false }];
  const parts: { text: string; match: boolean }[] = [];
  let start = 0,
    index = text.indexOf(query, start);
  while (index >= 0) {
    if (index > start) parts.push({ text: text.slice(start, index), match: false });
    parts.push({ text: text.slice(index, index + query.length), match: true });
    start = index + query.length;
    index = text.indexOf(query, start);
  }
  if (start < text.length) parts.push({ text: text.slice(start), match: false });
  return parts.length ? parts : [{ text, match: false }];
}
export interface ReadingBookmark {
  id: string;
  chapter: number;
  title: string;
  ratio: number;
  createdAt: string;
  page?: number;
  note?: string;
  unitKey?: string;
}
export function readBookmarks(key: string): ReadingBookmark[] {
  const stored = readStored<unknown>(key, []);
  return Array.isArray(stored)
    ? stored
        .filter(
          (v): v is ReadingBookmark =>
            !!v &&
            typeof v.id === "string" &&
            Number.isInteger(v.chapter) &&
            v.chapter >= 0 &&
            typeof v.title === "string" &&
            Number.isFinite(v.ratio) &&
            v.ratio >= 0 &&
            v.ratio <= 1 &&
            (v.page === undefined || (Number.isInteger(v.page) && v.page >= 0)),
        )
        .slice(0, 200)
    : [];
}
export type NovelPosition = { chapter: number; offset: number; ratio?: number; updatedAt: string };
export function novelResume(
  local: NovelPosition | null,
  cloud: {
    chapterIndex: number;
    offset: number;
    ratio?: number | null;
    updatedAt?: string | null;
  } | null,
  count: number,
): NovelPosition {
  const valid =
    local &&
    Number.isInteger(local.chapter) &&
    local.chapter >= 0 &&
    local.chapter < count &&
    Number.isFinite(local.offset) &&
    local.offset >= 0;
  if (valid && (!cloud || positionIsNewer(local.updatedAt, cloud.updatedAt)))
    return {
      ...local,
      ratio: Number.isFinite(local.ratio) ? clamp(local.ratio, 0, 1, 0) : undefined,
    };
  return {
    chapter: Math.trunc(clamp(cloud?.chapterIndex, 0, Math.max(0, count - 1), 0)),
    offset: clamp(cloud?.offset, 0, Number.MAX_SAFE_INTEGER, 0),
    updatedAt: cloud?.updatedAt || "",
    ...(cloud?.ratio != null && Number.isFinite(cloud.ratio)
      ? { ratio: clamp(cloud.ratio, 0, 1, 0) }
      : {}),
  };
}
