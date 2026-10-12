/** Permission selection preserves wildcard meaning when individual grants change. */
export function hasPermission(permissions: readonly string[], key: string): boolean {
  return (
    permissions.includes("*") ||
    permissions.includes(key) ||
    permissions.includes(`${key.split(".")[0]}.*`)
  );
}

export function selectPermissions(
  permissions: readonly string[],
  keys: readonly string[],
  enabled: boolean,
  catalog: readonly string[],
): string[] {
  // Expand wildcard grants before removing a selection so sibling grants survive.
  const expanded = new Set(permissions.filter((key) => key !== "*" && !key.endsWith(".*")));
  for (const key of catalog) if (hasPermission(permissions, key)) expanded.add(key);
  for (const key of keys) enabled ? expanded.add(key) : expanded.delete(key);
  return [...expanded];
}
