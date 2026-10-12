import { onBeforeUnmount, onMounted, ref } from "vue";

/** Keyboard navigation stays immediate; pointer-driven chrome uses CSS transitions. */
export function useReaderMotion() {
  const instant = ref(false);
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let animation: Animation | undefined;
  function cancelReveal() {
    animation?.cancel();
    animation = undefined;
  }
  function keyboard() {
    instant.value = true;
    cancelReveal();
  }
  function pointer() {
    instant.value = false;
  }
  function preferenceChanged() {
    cancelReveal();
  }
  function reveal(element: HTMLElement | null, skip = instant.value) {
    cancelReveal();
    if (!element || skip || instant.value || reduced.matches || !element.animate) return;
    const style = getComputedStyle(element);
    animation = element.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: parseFloat(style.getPropertyValue("--app-dur-micro")) || 180,
      easing: style.getPropertyValue("--app-ease-out").trim() || "cubic-bezier(0.23, 1, 0.32, 1)",
    });
  }
  onMounted(() => {
    window.addEventListener("keydown", keyboard, true);
    window.addEventListener("pointerdown", pointer, true);
    reduced.addEventListener("change", preferenceChanged);
  });
  onBeforeUnmount(() => {
    cancelReveal();
    window.removeEventListener("keydown", keyboard, true);
    window.removeEventListener("pointerdown", pointer, true);
    reduced.removeEventListener("change", preferenceChanged);
  });
  return { instant, reveal, cancelReveal };
}
