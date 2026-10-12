/** Read a failed local image ticket's error without downloading an image body. */
export async function comicImageError(
  url: string,
  signal?: AbortSignal,
  request: typeof fetch = fetch,
): Promise<string> {
  if (!url.startsWith("/api/media/resource/")) return "";
  try {
    const response = await request(url, { signal, headers: { Range: "bytes=0-0" } });
    if (!response.ok && response.headers.get("content-type")?.includes("application/json")) {
      const body = await response.json();
      if (typeof body.detail === "string") return body.detail.slice(0, 300);
    } else await response.body?.cancel();
    return response.ok ? "连接可能暂时中断，请重试图片" : `图片请求失败（HTTP ${response.status}）`;
  } catch {
    return signal?.aborted ? "" : "无法连接图片服务，请检查网络或稍后重试";
  }
}
