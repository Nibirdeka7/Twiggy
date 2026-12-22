/** Reusable fetch() ReadableStream SSE reader supporting Authorization headers + AbortController. */

export interface SSEEvent {
  event: string;
  data: unknown;
}

export interface StreamSSEOptions {
  url: string;
  method?: "GET" | "POST";
  headers?: Record<string, string>;
  body?: unknown;
  signal?: AbortSignal;
  onEvent: (evt: SSEEvent) => void;
}

function parseSSEBlock(block: string): SSEEvent | null {
  const lines = block.split(/\r?\n/);
  let eventName = "message";
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }

  if (dataLines.length === 0) return null;
  const raw = dataLines.join("\n");
  try {
    return { event: eventName, data: JSON.parse(raw) };
  } catch {
    return { event: eventName, data: raw };
  }
}

export async function streamSSE({
  url,
  method = "GET",
  headers = {},
  body,
  signal,
  onEvent,
}: StreamSSEOptions): Promise<void> {
  const reqHeaders = new Headers(headers);
  reqHeaders.set("Accept", "text/event-stream");
  if (body !== undefined && !reqHeaders.has("Content-Type")) {
    reqHeaders.set("Content-Type", "application/json");
  }

  const res = await fetch(url, {
    method,
    headers: reqHeaders,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal,
  });

  if (!res.ok) {
    let message = `SSE request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.error?.message) {
        message = data.error.message;
      } else if (data?.detail) {
        message = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      }
    } catch {
      // ignore non-JSON body
    }
    throw new Error(message);
  }

  if (!res.body) {
    throw new Error("Streaming response body is unavailable.");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const chunks = buffer.split(/\r?\n\r?\n/);
      buffer = chunks.pop() ?? "";
      for (const chunk of chunks) {
        const evt = parseSSEBlock(chunk);
        if (evt) onEvent(evt);
      }
    }

    buffer += decoder.decode();
    if (buffer.trim()) {
      const evt = parseSSEBlock(buffer);
      if (evt) onEvent(evt);
    }
  } finally {
    reader.releaseLock();
  }
}
