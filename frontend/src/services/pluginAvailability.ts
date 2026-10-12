import { shallowRef } from "vue";

export interface PluginCapabilities {
  plugins?: Record<string, boolean>;
  permissions?: Record<string, boolean>;
}

export const pluginCapabilities = shallowRef<PluginCapabilities | null>(null);
let epoch = 0;
export const beginCapabilitiesRefresh = () => ++epoch;
export function applyCapabilities(value: PluginCapabilities, ticket?: number) {
  if (ticket !== undefined && ticket !== epoch) return;
  epoch++;
  const next = { plugins: value.plugins, permissions: value.permissions };
  if (JSON.stringify(pluginCapabilities.value) !== JSON.stringify(next))
    pluginCapabilities.value = next;
}
export function pluginAvailable(name: string): boolean {
  return !pluginCapabilities.value?.plugins || pluginCapabilities.value.plugins[name] === true;
}
export function permissionAvailable(key: string): boolean {
  return (
    !pluginCapabilities.value?.permissions || pluginCapabilities.value.permissions[key] === true
  );
}
export function routePluginAvailable(meta: Record<string, unknown>, name?: unknown): boolean {
  if (typeof meta.plugin === "string" && !pluginAvailable(meta.plugin)) return false;
  return !meta.pluginUi || (typeof name === "string" && pluginAvailable(name));
}
