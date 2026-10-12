import { ref } from "vue";

/** Decode offscreen and paint a persistent canvas; failed frames keep the last image. */
export function useBrowserFrames(options: {
  sessionId: () => string | undefined;
  canvas: () => HTMLCanvasElement | null;
  load: (id: string, signal: AbortSignal) => Promise<Blob>;
  onError: (error: unknown) => boolean;
}) {
  const hasFrame = ref(false);
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let request: AbortController | undefined;

  function stop(clear = false) {
    generation++;
    clearTimeout(timer);
    timer = undefined;
    request?.abort();
    request = undefined;
    if (clear) hasFrame.value = false;
  }

  async function loadFrame(epoch: number) {
    const id = options.sessionId();
    if (!id || epoch !== generation) return;
    const controller = new AbortController();
    request = controller;
    let bitmap: ImageBitmap | undefined;
    let retry = true;
    try {
      const blob = await options.load(id, controller.signal);
      if (epoch !== generation || options.sessionId() !== id) return;
      bitmap = await createImageBitmap(blob);
      if (epoch !== generation || options.sessionId() !== id) return;
      const context = options.canvas()?.getContext("2d");
      if (context) {
        context.drawImage(bitmap, 0, 0, context.canvas.width, context.canvas.height);
        hasFrame.value = true;
      }
    } catch (error) {
      if (epoch === generation && !controller.signal.aborted) retry = options.onError(error);
    } finally {
      bitmap?.close();
      if (request === controller) request = undefined;
      if (retry && epoch === generation && options.sessionId() === id) {
        timer = setTimeout(() => {
          void loadFrame(epoch);
        }, 450);
      }
    }
  }

  function start() {
    stop();
    void loadFrame(generation);
  }

  return { hasFrame, start, stop };
}
