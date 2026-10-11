import { ref } from "vue";

/** A fresh identifier per tab/load; it never grants server permissions. */
const bytes = new Uint8Array(16);
crypto.getRandomValues(bytes);
export const interactionClient = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
export let interactionEnabled = false;
export const pendingRuleRequests = ref(0);
const pending = new WeakSet<object>();
export function beginRuleRequest(request: object) {
  if (pending.has(request)) return;
  pending.add(request);
  pendingRuleRequests.value++;
}
export function endRuleRequest(request?: object) {
  if (!request || !pending.delete(request)) return;
  pendingRuleRequests.value--;
}
export function enableRuleInteraction(enabled: boolean) {
  interactionEnabled = enabled;
}
