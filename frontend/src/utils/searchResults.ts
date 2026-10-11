import type { BookResult } from "@/api/client";

/** Combine matching titles without discarding any distinct source/edition. */
export function groupSearchResults(items: BookResult[]): BookResult[][] {
  const groups = new Map<string, BookResult[]>();
  const seen = new Set<string>();
  for (const item of items) {
    const identity = JSON.stringify([item.origin, item.bookUrl]);
    if (seen.has(identity)) continue;
    seen.add(identity);
    const key = JSON.stringify([item.name, item.author ?? ""]);
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  return [...groups.values()];
}
