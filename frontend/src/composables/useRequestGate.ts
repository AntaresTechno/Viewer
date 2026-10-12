import { onScopeDispose } from "vue";

/** Only the latest request in this component may publish its result. */
export function useRequestGate() {
  let version = 0;
  let disposed = false;
  onScopeDispose(() => {
    disposed = true;
    version++;
  });
  return {
    invalidate() {
      version++;
    },
    start() {
      const current = ++version;
      return () => !disposed && current === version;
    },
  };
}
