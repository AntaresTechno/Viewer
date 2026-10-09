/** A fresh identifier per tab/load; it never grants server permissions. */
const bytes = new Uint8Array(16);
crypto.getRandomValues(bytes);
export const interactionClient = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
export let interactionEnabled = false;
export function enableRuleInteraction(enabled: boolean) {
  interactionEnabled = enabled;
}
