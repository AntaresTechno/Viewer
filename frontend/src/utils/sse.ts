/** Decode complete SSE messages across UTF-8 and arbitrary transport chunks. */
export async function readSSE(response: Response, receive: (event: string, data: unknown) => void) {
  if (!response.body || !response.headers.get("content-type")?.includes("text/event-stream"))
    throw new Error("搜索流响应无效，请重试");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "",
    completed = false;
  function dispatch() {
    let match: RegExpExecArray | null;
    while ((match = /\r?\n\r?\n/.exec(buffer))) {
      const block = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
      }
      if (!data.length) continue;
      receive(event, JSON.parse(data.join("\n")));
      if (event === "done") completed = true;
    }
  }
  try {
    while (true) {
      const chunk = await reader.read();
      buffer += decoder.decode(chunk.value, { stream: !chunk.done });
      dispatch();
      if (chunk.done) break;
    }
    if (!completed) throw new Error("搜索连接已中断，已收到的结果已保留，请重新搜索");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
