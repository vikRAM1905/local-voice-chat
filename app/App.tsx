import { StatusBar } from "expo-status-bar";
import { activateKeepAwakeAsync, deactivateKeepAwake } from "expo-keep-awake";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { enqueuePcmPlayback, startRecording, stopRecording } from "./src/audio";
import { LlmMode, ServerMessage, VoiceClient } from "./src/voiceClient";

const STORAGE_URL = "lvc_server_url";
const STORAGE_PRESET = "lvc_preset";
const STORAGE_LANG = "lvc_language";
const DEFAULT_URL = "http://127.0.0.1:8787";

type ChatLine = { id: string; role: "user" | "assistant" | "system"; text: string };

export default function App() {
  const [serverUrl, setServerUrl] = useState(DEFAULT_URL);
  const [preset, setPreset] = useState<"balanced" | "fast">("balanced");
  const [language, setLanguage] = useState<"en" | "ta">("en");
  const [connected, setConnected] = useState(false);
  const [mode, setMode] = useState<LlmMode>("unknown");
  const [model, setModel] = useState<string | null>(null);
  const [phase, setPhase] = useState("idle");
  const [recording, setRecording] = useState(false);
  const [lines, setLines] = useState<ChatLine[]>([]);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const clientRef = useRef<VoiceClient | null>(null);
  const assistantBuf = useRef("");

  const modeLabel = useMemo(() => {
    if (!connected) return "Offline";
    if (mode === "local") return "Local";
    if (mode === "cloud") return "Cloud";
    if (mode === "offline") return "No LLM";
    return "Connecting";
  }, [connected, mode]);

  const modeColor = useMemo(() => {
    if (!connected || mode === "offline") return "#8B7355";
    if (mode === "cloud") return "#C4A35A";
    if (mode === "local") return "#3D7A5A";
    return "#6B7280";
  }, [connected, mode]);

  const appendLine = useCallback((role: ChatLine["role"], text: string) => {
    setLines((prev) => [
      ...prev,
      { id: `${Date.now()}-${Math.random()}`, role, text },
    ]);
  }, []);

  const handleMessage = useCallback(
    (msg: ServerMessage) => {
      if (msg.type === "mode") {
        setMode(msg.mode);
        setModel(msg.model ?? null);
      } else if (msg.type === "status") {
        setPhase(msg.phase);
      } else if (msg.type === "transcript" && msg.role === "user") {
        appendLine("user", msg.text);
        assistantBuf.current = "";
      } else if (msg.type === "assistant_delta") {
        assistantBuf.current += msg.text;
        setLines((prev) => {
          const copy = [...prev];
          const last = copy[copy.length - 1];
          if (last?.role === "assistant" && last.id.startsWith("live-")) {
            copy[copy.length - 1] = { ...last, text: assistantBuf.current };
            return copy;
          }
          return [
            ...copy,
            { id: `live-${Date.now()}`, role: "assistant", text: assistantBuf.current },
          ];
        });
      } else if (msg.type === "assistant_done") {
        assistantBuf.current = msg.text;
        setLines((prev) => {
          const copy = [...prev];
          const last = copy[copy.length - 1];
          if (last?.role === "assistant") {
            copy[copy.length - 1] = {
              id: `${Date.now()}`,
              role: "assistant",
              text: msg.text,
            };
            return copy;
          }
          return [...copy, { id: `${Date.now()}`, role: "assistant", text: msg.text }];
        });
      } else if (msg.type === "audio") {
        enqueuePcmPlayback(msg.data, msg.sample_rate, msg.channels);
      } else if (msg.type === "error") {
        setError(msg.message);
      } else if (msg.type === "language") {
        if (msg.language === "en" || msg.language === "ta") {
          setLanguage(msg.language);
        }
      } else if (msg.type === "cleared") {
        setLines([]);
      }
    },
    [appendLine]
  );

  const connect = useCallback(
    async (url: string) => {
      setError(null);
      clientRef.current?.close();
      const client = new VoiceClient(url, {
        onOpen: () => {
          setConnected(true);
          setPhase("idle");
        },
        onClose: () => {
          setConnected(false);
          setMode("unknown");
        },
        onError: () => setError("Connection error — check server URL and that the Mac backend is running"),
        onMessage: handleMessage,
      });
      clientRef.current = client;
      client.connect();
    },
    [handleMessage]
  );

  useEffect(() => {
    (async () => {
      const savedUrl = (await AsyncStorage.getItem(STORAGE_URL)) || DEFAULT_URL;
      const savedPreset =
        ((await AsyncStorage.getItem(STORAGE_PRESET)) as "balanced" | "fast") ||
        "balanced";
      const savedLang =
        ((await AsyncStorage.getItem(STORAGE_LANG)) as "en" | "ta") || "en";
      setServerUrl(savedUrl);
      setPreset(savedPreset);
      setLanguage(savedLang);
      await connect(savedUrl);
      // Apply language after socket opens
      setTimeout(() => {
        try {
          clientRef.current?.setPreset(savedPreset);
          clientRef.current?.setLanguage(savedLang);
        } catch {
          /* ignore */
        }
      }, 400);
    })();
    return () => {
      clientRef.current?.close();
      deactivateKeepAwake();
    };
  }, [connect]);

  const saveSettings = async () => {
    await AsyncStorage.setItem(STORAGE_URL, serverUrl.trim());
    await AsyncStorage.setItem(STORAGE_PRESET, preset);
    await AsyncStorage.setItem(STORAGE_LANG, language);
    await connect(serverUrl.trim());
    setTimeout(() => {
      try {
        clientRef.current?.setPreset(preset);
        clientRef.current?.setLanguage(language);
      } catch {
        /* connect race */
      }
    }, 400);
    setShowSettings(false);
  };

  const onPressInMic = async () => {
    if (!connected || phase === "thinking" || phase === "speaking" || phase === "transcribing") {
      return;
    }
    setError(null);
    setRecording(true);
    await activateKeepAwakeAsync();
    try {
      await startRecording();
    } catch (e) {
      setRecording(false);
      setError(e instanceof Error ? e.message : "Mic failed");
      deactivateKeepAwake();
    }
  };

  const onPressOutMic = async () => {
    if (!recording) return;
    setRecording(false);
    try {
      const clip = await stopRecording();
      deactivateKeepAwake();
      if (!clip) {
        setError("No audio captured");
        return;
      }
      clientRef.current?.sendUtterance(clip.base64, clip.format);
    } catch (e) {
      deactivateKeepAwake();
      setError(e instanceof Error ? e.message : "Failed to send audio");
    }
  };

  const sendText = () => {
    const text = draft.trim();
    if (!text || !connected) return;
    setDraft("");
    try {
      clientRef.current?.sendText(text);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Send failed");
    }
  };

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar style="light" />
      <View style={styles.header}>
        <View>
          <Text style={styles.brand}>Local Voice</Text>
          <Text style={styles.sub}>
            {language === "ta" ? "தமிழ்" : "English"}
            {model ? ` · ${modeLabel} · ${model}` : ` · ${modeLabel}`}
          </Text>
        </View>
        <View style={styles.headerRight}>
          <View style={[styles.badge, { backgroundColor: modeColor }]}>
            <Text style={styles.badgeText}>{modeLabel}</Text>
          </View>
          <Pressable onPress={() => setShowSettings((v) => !v)} style={styles.gear}>
            <Text style={styles.gearText}>{showSettings ? "Close" : "Settings"}</Text>
          </Pressable>
        </View>
      </View>

      {showSettings ? (
        <View style={styles.settings}>
          <Text style={styles.label}>Server URL (Mac LAN or Tailscale)</Text>
          <TextInput
            style={styles.input}
            value={serverUrl}
            onChangeText={setServerUrl}
            autoCapitalize="none"
            autoCorrect={false}
            placeholder="http://192.168.x.x:8787"
            placeholderTextColor="#8A8175"
          />
          <Text style={styles.label}>Language / மொழி</Text>
          <View style={styles.row}>
            {(
              [
                { code: "en", label: "English" },
                { code: "ta", label: "தமிழ்" },
              ] as const
            ).map((opt) => (
              <Pressable
                key={opt.code}
                onPress={() => setLanguage(opt.code)}
                style={[styles.chip, language === opt.code && styles.chipOn]}
              >
                <Text
                  style={[styles.chipText, language === opt.code && styles.chipTextOn]}
                >
                  {opt.label}
                </Text>
              </Pressable>
            ))}
          </View>
          <Text style={styles.label}>Preset</Text>
          <View style={styles.row}>
            {(["balanced", "fast"] as const).map((p) => (
              <Pressable
                key={p}
                onPress={() => setPreset(p)}
                style={[styles.chip, preset === p && styles.chipOn]}
              >
                <Text style={[styles.chipText, preset === p && styles.chipTextOn]}>
                  {p === "balanced" ? "Balanced (7B)" : "Fast (3B)"}
                </Text>
              </Pressable>
            ))}
          </View>
          {language === "ta" ? (
            <Text style={styles.langHint}>
              தமிழ்: Whisper STT + Piper ta_IN குரல். பதில்கள் தமிழ் எழுத்தில் வரும் (7B
              மாடல் பரிந்துரை).
            </Text>
          ) : null}
          <View style={styles.row}>
            <Pressable style={styles.primaryBtn} onPress={saveSettings}>
              <Text style={styles.primaryBtnText}>Save & reconnect</Text>
            </Pressable>
            <Pressable
              style={styles.secondaryBtn}
              onPress={() => clientRef.current?.clearHistory()}
            >
              <Text style={styles.secondaryBtnText}>Clear chat</Text>
            </Pressable>
          </View>
        </View>
      ) : null}

      <ScrollView style={styles.chat} contentContainerStyle={styles.chatContent}>
        {lines.length === 0 ? (
          <Text style={styles.hint}>
            {language === "ta"
              ? "மைக்ரோஃபோனை அழுத்தி தமிழில் பேசுங்கள். Whisper + Ollama உங்கள் Mac-இல் இயங்கும்."
              : "Hold the mic and speak. Your Mac runs Whisper + Ollama locally — free and unlimited."}
          </Text>
        ) : (
          lines.map((line) => (
            <View
              key={line.id}
              style={[
                styles.bubble,
                line.role === "user" ? styles.userBubble : styles.assistantBubble,
              ]}
            >
              <Text style={styles.bubbleRole}>
                {line.role === "user"
                  ? language === "ta"
                    ? "நீங்கள்"
                    : "You"
                  : language === "ta"
                    ? "உதவியாளர்"
                    : "Assistant"}
              </Text>
              <Text style={styles.bubbleText}>{line.text}</Text>
            </View>
          ))
        )}
        {phase !== "idle" && phase !== "listening" ? (
          <View style={styles.phaseRow}>
            <ActivityIndicator color="#C4A35A" />
            <Text style={styles.phaseText}>{phase}</Text>
          </View>
        ) : null}
        {error ? <Text style={styles.error}>{error}</Text> : null}
      </ScrollView>

      <View style={styles.composer}>
        <TextInput
          style={styles.textBox}
          value={draft}
          onChangeText={setDraft}
          placeholder={language === "ta" ? "அல்லது தட்டச்சு செய்யுங்கள்…" : "Or type a message…"}
          placeholderTextColor="#8A8175"
          onSubmitEditing={sendText}
          returnKeyType="send"
        />
        <Pressable style={styles.sendBtn} onPress={sendText}>
          <Text style={styles.sendBtnText}>{language === "ta" ? "அனுப்பு" : "Send"}</Text>
        </Pressable>
      </View>

      <View style={styles.micWrap}>
        <Pressable
          onPressIn={onPressInMic}
          onPressOut={onPressOutMic}
          style={[styles.mic, recording && styles.micActive, !connected && styles.micDisabled]}
        >
          <Text style={styles.micText}>
            {recording
              ? language === "ta"
                ? "கேட்கிறது…"
                : "Listening…"
              : language === "ta"
                ? "அழுத்தி பேசுங்கள்"
                : "Hold to talk"}
          </Text>
        </Pressable>
        <Text style={styles.micHint}>
          {connected
            ? language === "ta"
              ? `நிலை: ${phase}`
              : `Phase: ${phase}`
            : language === "ta"
              ? "Mac சேவையுடன் இணைக்கப்படவில்லை"
              : "Not connected to Mac backend"}
        </Text>
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: {
    flex: 1,
    backgroundColor: "#1A1612",
  },
  header: {
    paddingHorizontal: 20,
    paddingTop: 12,
    paddingBottom: 10,
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: "#3A3228",
  },
  brand: {
    color: "#F3EDE3",
    fontSize: 28,
    fontWeight: "700",
    letterSpacing: -0.5,
  },
  sub: {
    color: "#A89B8C",
    marginTop: 2,
    fontSize: 13,
  },
  headerRight: {
    alignItems: "flex-end",
    gap: 8,
  },
  badge: {
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 6,
  },
  badgeText: {
    color: "#FFF",
    fontSize: 12,
    fontWeight: "600",
  },
  gear: {
    paddingVertical: 4,
  },
  gearText: {
    color: "#C4A35A",
    fontSize: 14,
    fontWeight: "600",
  },
  settings: {
    padding: 20,
    gap: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: "#3A3228",
    backgroundColor: "#221C16",
  },
  label: {
    color: "#A89B8C",
    fontSize: 13,
    fontWeight: "600",
  },
  input: {
    backgroundColor: "#2A231C",
    color: "#F3EDE3",
    borderRadius: 10,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderWidth: 1,
    borderColor: "#3A3228",
  },
  row: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 10,
    alignItems: "center",
  },
  chip: {
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: "#3A3228",
    backgroundColor: "#2A231C",
  },
  chipOn: {
    backgroundColor: "#3D7A5A",
    borderColor: "#3D7A5A",
  },
  chipText: {
    color: "#A89B8C",
    fontWeight: "600",
  },
  chipTextOn: {
    color: "#FFF",
  },
  langHint: {
    color: "#A89B8C",
    fontSize: 12,
    lineHeight: 18,
  },
  primaryBtn: {
    backgroundColor: "#C4A35A",
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: 10,
  },
  primaryBtnText: {
    color: "#1A1612",
    fontWeight: "700",
  },
  secondaryBtn: {
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: "#3A3228",
  },
  secondaryBtnText: {
    color: "#F3EDE3",
    fontWeight: "600",
  },
  chat: {
    flex: 1,
  },
  chatContent: {
    padding: 20,
    gap: 12,
    paddingBottom: 24,
  },
  hint: {
    color: "#8A8175",
    fontSize: 16,
    lineHeight: 24,
  },
  bubble: {
    borderRadius: 14,
    padding: 14,
    maxWidth: "92%",
  },
  userBubble: {
    alignSelf: "flex-end",
    backgroundColor: "#2F4A3A",
  },
  assistantBubble: {
    alignSelf: "flex-start",
    backgroundColor: "#2A231C",
    borderWidth: 1,
    borderColor: "#3A3228",
  },
  bubbleRole: {
    color: "#A89B8C",
    fontSize: 11,
    fontWeight: "700",
    marginBottom: 4,
    textTransform: "uppercase",
    letterSpacing: 0.6,
  },
  bubbleText: {
    color: "#F3EDE3",
    fontSize: 16,
    lineHeight: 22,
  },
  phaseRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  phaseText: {
    color: "#C4A35A",
    textTransform: "capitalize",
  },
  error: {
    color: "#E07A5F",
    marginTop: 8,
  },
  composer: {
    flexDirection: "row",
    gap: 8,
    paddingHorizontal: 16,
    paddingBottom: 8,
    alignItems: "center",
  },
  textBox: {
    flex: 1,
    backgroundColor: "#2A231C",
    color: "#F3EDE3",
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderWidth: 1,
    borderColor: "#3A3228",
  },
  sendBtn: {
    backgroundColor: "#3D7A5A",
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: 12,
  },
  sendBtnText: {
    color: "#FFF",
    fontWeight: "700",
  },
  micWrap: {
    alignItems: "center",
    paddingBottom: 28,
    paddingTop: 8,
  },
  mic: {
    width: 180,
    height: 180,
    borderRadius: 90,
    backgroundColor: "#C4A35A",
    alignItems: "center",
    justifyContent: "center",
    shadowColor: "#C4A35A",
    shadowOpacity: 0.35,
    shadowRadius: 24,
    shadowOffset: { width: 0, height: 8 },
  },
  micActive: {
    backgroundColor: "#E07A5F",
    transform: [{ scale: 1.04 }],
  },
  micDisabled: {
    opacity: 0.45,
  },
  micText: {
    color: "#1A1612",
    fontWeight: "800",
    fontSize: 18,
  },
  micHint: {
    marginTop: 12,
    color: "#8A8175",
    fontSize: 13,
  },
});
