export type LlmMode = "local" | "cloud" | "offline" | "unknown";

export type PhoneAction = {
  type: string;
  number?: string;
  phone?: string;
  body?: string;
  text?: string;
  to?: string;
  subject?: string;
  url?: string;
  query?: string;
  name?: string;
};

export type ServerMessage =
  | { type: "ready"; session_id: string; sample_rate: number; protocol: string; language?: string }
  | { type: "pong" }
  | { type: "mode"; mode: LlmMode; model?: string | null }
  | { type: "status"; phase: string }
  | { type: "transcript"; role: "user" | "assistant"; text: string }
  | { type: "assistant_delta"; text: string }
  | { type: "assistant_done"; text: string }
  | {
      type: "audio";
      format: string;
      sample_rate: number;
      channels: number;
      data: string;
      text?: string;
    }
  | { type: "action"; action: PhoneAction }
  | { type: "error"; message: string }
  | {
      type: "config_ok";
      sample_rate: number;
      language?: string;
      preset?: string;
      model?: string;
      continuous_mode?: boolean;
    }
  | {
      type: "language";
      language: string;
      label?: string;
      whisper?: string;
      tts_voice?: string;
      model?: string;
    }
  | { type: "cleared" };

export type VoiceClientHandlers = {
  onMessage: (msg: ServerMessage) => void;
  onOpen?: () => void;
  onClose?: () => void;
  onError?: (err: Event | string) => void;
};

function toWsUrl(httpUrl: string): string {
  const trimmed = httpUrl.trim().replace(/\/$/, "");
  if (trimmed.startsWith("ws://") || trimmed.startsWith("wss://")) {
    return `${trimmed}/ws/voice`;
  }
  if (trimmed.startsWith("https://")) {
    return `${trimmed.replace("https://", "wss://")}/ws/voice`;
  }
  if (trimmed.startsWith("http://")) {
    return `${trimmed.replace("http://", "ws://")}/ws/voice`;
  }
  return `ws://${trimmed}/ws/voice`;
}

export class VoiceClient {
  private ws: WebSocket | null = null;
  private url: string;
  private handlers: VoiceClientHandlers;

  constructor(serverUrl: string, handlers: VoiceClientHandlers) {
    this.url = toWsUrl(serverUrl);
    this.handlers = handlers;
  }

  connect() {
    this.close();
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.onopen = () => this.handlers.onOpen?.();
    ws.onclose = () => this.handlers.onClose?.();
    ws.onerror = (e) => this.handlers.onError?.(e);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(String(ev.data)) as ServerMessage;
        this.handlers.onMessage(msg);
      } catch {
        this.handlers.onError?.("Failed to parse server message");
      }
    };
  }

  close() {
    if (this.ws) {
      try {
        this.ws.close();
      } catch {
        /* ignore */
      }
      this.ws = null;
    }
  }

  get connected() {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  send(payload: Record<string, unknown>) {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      throw new Error("Not connected");
    }
    this.ws.send(JSON.stringify(payload));
  }

  ping() {
    this.send({ type: "ping" });
  }

  setConfig(cfg: Record<string, unknown>) {
    this.send({ type: "config", ...cfg });
  }

  setPreset(preset: "balanced" | "fast" | "quality") {
    this.send({ type: "config", preset });
  }

  setLanguage(language: "en" | "ta") {
    this.send({ type: "config", language });
  }

  clearHistory() {
    this.send({ type: "clear" });
  }

  sendText(text: string) {
    this.send({ type: "text", text });
  }

  sendUtterance(base64: string, format: string) {
    this.send({ type: "utterance", data: base64, format });
  }
}
