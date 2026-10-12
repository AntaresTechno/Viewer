import type Hls from "hls.js";

type HlsModule = typeof import("hls.js");
export function isHlsStream(url: string, mime = "") {
  return /mpegurl/i.test(mime) || /\.m3u8(?:[?#]|$)/i.test(url);
}

/** One source owner; late imports and HLS events cannot replace a newer episode. */
export function mediaStreamController(loadHls: () => Promise<HlsModule> = () => import("hls.js")) {
  let generation = 0;
  let player: Hls | undefined;
  let element: HTMLMediaElement | undefined;
  let removeErrorListener: (() => void) | undefined;
  function destroy() {
    generation++;
    removeErrorListener?.();
    removeErrorListener = undefined;
    player?.destroy();
    player = undefined;
    if (element) {
      element.removeAttribute("src");
      element.load();
      element = undefined;
    }
  }
  async function connect(
    el: HTMLMediaElement,
    url: string,
    mime: string,
    onError: (message: string) => void,
  ) {
    destroy();
    element = el;
    const current = generation;
    const mediaError = () => {
      if (current === generation) onError("媒体加载失败，请重新加载或更换来源");
    };
    el.addEventListener("error", mediaError);
    removeErrorListener = () => el.removeEventListener("error", mediaError);
    if (!isHlsStream(url, mime) || el.canPlayType("application/vnd.apple.mpegurl")) {
      el.src = url;
      return;
    }
    try {
      const { default: HlsPlayer } = await loadHls();
      if (current !== generation) return;
      if (!HlsPlayer.isSupported()) {
        onError("当前浏览器不支持此视频格式");
        return;
      }
      const hls = new HlsPlayer();
      player = hls;
      hls.on(HlsPlayer.Events.ERROR, (_event, data) => {
        if (current !== generation || !data.fatal) return;
        onError("视频流加载失败，请重新加载或更换来源");
      });
      hls.attachMedia(el);
      hls.loadSource(url);
    } catch {
      if (current === generation) onError("视频播放器加载失败，请刷新页面");
    }
  }
  return { connect, destroy };
}
