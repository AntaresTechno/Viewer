// Privacy settings and full storage must not turn successful sign-in into an error.
const fallback = new Map<string, string>();
const pending = new Set<string>();
export function readStorage(key: string): string | null {
  if (pending.has(key)) return fallback.get(key) ?? null;
  try {
    return localStorage.getItem(key);
  } catch {
    return fallback.get(key) ?? null;
  }
}
export function writeStorage(key: string, value: string | null) {
  if (value === null) fallback.delete(key);
  else fallback.set(key, value);
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
    pending.delete(key);
  } catch {
    pending.add(key);
  }
}
