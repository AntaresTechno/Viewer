import { splitGroups } from "./sourceGroups";

type ScopeSource = { id: number; sourceUrl: string; sourceGroup?: string | null };

/** MD3 BookSearchScope.kt: undefined means all; [] means no matching source. */
export function resolveSearchScope(raw: string, sources: ScopeSource[]): number[] | undefined {
  let urls: string[] = [];
  let groups: string[] = [];
  let parsed = false;
  const primitive = (value: unknown): string | undefined =>
    value !== null && ["string", "number", "boolean"].includes(typeof value)
      ? String(value)
      : undefined;
  try {
    const data = JSON.parse(raw);
    if (data?.type === "source") {
      parsed = true;
      urls = (Array.isArray(data.sources) ? data.sources : [])
        .map((item: { url?: unknown } | null) => primitive(item?.url))
        .filter((url: string | undefined): url is string => !!url?.trim());
    } else if (data?.type === "group") {
      parsed = true;
      groups = (Array.isArray(data.groups) ? data.groups : [])
        .map(primitive)
        .filter((group: string | undefined): group is string => !!group?.trim());
    }
  } catch {
    /* Legacy scopes are plain strings. */
  }
  if (!parsed) {
    const items = raw.split(",").filter((item) => item.trim());
    const sourceItems = items.filter(
      (item) => item.indexOf("::") > 0 && item.indexOf("::") < item.length - 2,
    );
    if (items.length && sourceItems.length === items.length) {
      urls = sourceItems.map((item) => item.slice(item.indexOf("::") + 2));
    } else groups = items;
  }
  if (!urls.length && !groups.length) return undefined;
  return sources
    .filter((source) =>
      urls.length
        ? urls.includes(source.sourceUrl)
        : splitGroups(source.sourceGroup).some((group) => groups.includes(group)),
    )
    .map((source) => source.id);
}
