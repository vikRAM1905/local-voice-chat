import { StatusBar } from "expo-status-bar";
import { activateKeepAwakeAsync, deactivateKeepAwake } from "expo-keep-awake";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { LinearGradient } from "expo-linear-gradient";
import * as Haptics from "expo-haptics";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  Animated,
  AppState,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { executePhoneAction } from "./src/actions";
import {
  enqueuePcmPlayback,
  getMetering,
  isPlaybackBusy,
  startRecording,
  stopRecording,
} from "./src/audio";
import { colors } from "./src/theme";
import { LlmMode, ServerMessage, VoiceClient } from "./src/voiceClient";

const STORAGE_URL = "lvc_server_url";
const STORAGE_PRESET = "lvc_preset";
const STORAGE_LANG = "lvc_language";
const STORAGE_CONT = "lvc_continuous";
const STORAGE_TEMP = "lvc_temperature";
const STORAGE_TOKENS = "lvc_max_tokens";
const STORAGE_SPEAK = "lvc_auto_speak";
// Android over USB uses adb reverse → Mac localhost (most reliable).
// Wi‑Fi-only devices can set the LAN IP in Settings (e.g. http://192.168.1.2:8787).
const DEFAULT_URL = "http://127.0.0.1:8787";

type ChatLine = { id: string; role: "user" | "assistant" | "system"; text: string };
type Preset = "fast" | "balanced" | "quality";

const SPEECH_THRESHOLD = -35; // dB-ish metering
const SILENCE_MS = 1100;
const MAX_UTTERANCE_MS = 20000;

export default function App() {
  const [serverUrl, setServerUrl] = useState(DEFAULT_URL);
  const [preset, setPreset] = useState<Preset>("quality");
  const [language, setLanguage] = useState<"en" | "ta">("ta");
  const [continuous, setContinuous] = useState(true);
  const [autoSpeak, setAutoSpeak] = useState(true);
  const [temperature, setTemperature] = useState(0.7);
  const [maxTokens, setMaxTokens] = useState(512);
  const [connected, setConnected] = useState(false);
  const [appActive, setAppActive] = useState(true);
  const [mode, setMode] = useState<LlmMode>("unknown");
  const [model, setModel] = useState<string | null>(null);
  const [phase, setPhase] = useState("idle");
  const [recording, setRecording] = useState(false);
  const [lines, setLines] = useState<ChatLine[]>([]);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [actionNote, setActionNote] = useState<string | null>(null);
  const [level, setLevel] = useState(0);

  const clientRef = useRef<VoiceClient | null>(null);
  const assistantBuf = useRef("");
  const pulse = useRef(new Animated.Value(1)).current;
  const continuousRef = useRef(continuous);
  const phaseRef = useRef(phase);
  const vadTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const listeningRef = useRef(false);

  useEffect(() => {
    continuousRef.current = continuous;
  }, [continuous]);
  useEffect(() => {
    phaseRef.current = phase;
  }, [phase]);

  const modeLabel = useMemo(() => {
    if (!connected) return language === "ta" ? "இணைப்பில்லை" : "Offline";
    if (mode === "local") return language === "ta" ? "உள்ளமை" : "Local";
    if (mode === "cloud") return "Cloud";
    return language === "ta" ? "மாதிரி இல்லை" : "No LLM";
  }, [connected, mode, language]);

  const appendLine = useCallback((role: ChatLine["role"], text: string) => {
    setLines((prev) => [...prev, { id: `${Date.now()}-${Math.random()}`, role, text }]);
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
            copy[copy.length - 1] = { id: `${Date.now()}`, role: "assistant", text: msg.text };
            return copy;
          }
          return [...copy, { id: `${Date.now()}`, role: "assistant", text: msg.text }];
        });
      } else if (msg.type === "audio") {
        enqueuePcmPlayback(msg.data, msg.sample_rate, msg.channels);
      } else if (msg.type === "action") {
        void (async () => {
          try {
            // Opening another app backgrounds us (ChatGPT/Gemini-style handoff)
            const note = await executePhoneAction(msg.action);
            setActionNote(note);
            Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success);
            // Pause auto-listen while we're in the background
            listeningRef.current = false;
            setRecording(false);
          } catch (e) {
            setError(e instanceof Error ? e.message : "Action failed");
          }
        })();
      } else if (msg.type === "language") {
        if (msg.language === "en" || msg.language === "ta") setLanguage(msg.language);
        if (msg.model) setModel(msg.model);
      } else if (msg.type === "error") {
        setError(msg.message);
      } else if (msg.type === "cleared") {
        setLines([]);
      }
    },
    [appendLine]
  );

  const pushConfig = useCallback(() => {
    try {
      clientRef.current?.setConfig({
        language,
        preset,
        temperature,
        max_tokens: maxTokens,
        continuous_mode: continuous,
        auto_speak: autoSpeak,
      });
    } catch {
      /* ignore */
    }
  }, [language, preset, temperature, maxTokens, continuous, autoSpeak]);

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
        onError: () =>
          setError(
            language === "ta"
              ? "இணைப்பு பிழை — Mac சேவையைச் சரிபார்க்கவும்"
              : "Connection error — check Mac backend"
          ),
        onMessage: handleMessage,
      });
      clientRef.current = client;
      client.connect();
    },
    [handleMessage, language]
  );

  useEffect(() => {
    (async () => {
      const savedUrl = (await AsyncStorage.getItem(STORAGE_URL)) || DEFAULT_URL;
      const savedPreset =
        ((await AsyncStorage.getItem(STORAGE_PRESET)) as Preset) || "quality";
      const savedLang =
        ((await AsyncStorage.getItem(STORAGE_LANG)) as "en" | "ta") || "ta";
      const savedCont = (await AsyncStorage.getItem(STORAGE_CONT)) !== "0";
      const savedSpeak = (await AsyncStorage.getItem(STORAGE_SPEAK)) !== "0";
      const savedTemp = Number((await AsyncStorage.getItem(STORAGE_TEMP)) || "0.7");
      const savedTokens = Number((await AsyncStorage.getItem(STORAGE_TOKENS)) || "512");
      setServerUrl(savedUrl);
      setPreset(savedPreset);
      setLanguage(savedLang);
      setContinuous(savedCont);
      setAutoSpeak(savedSpeak);
      setTemperature(Number.isFinite(savedTemp) ? savedTemp : 0.7);
      setMaxTokens(Number.isFinite(savedTokens) ? savedTokens : 512);
      await connect(savedUrl);
      setTimeout(() => {
        try {
          clientRef.current?.setConfig({
            language: savedLang,
            preset: savedPreset,
            temperature: Number.isFinite(savedTemp) ? savedTemp : 0.7,
            max_tokens: Number.isFinite(savedTokens) ? savedTokens : 512,
            continuous_mode: savedCont,
            auto_speak: savedSpeak,
          });
        } catch {
          /* ignore */
        }
      }, 500);
    })();
    const sub = AppState.addEventListener("change", (next) => {
      setAppActive(next === "active");
      if (next !== "active") {
        // Minimized / another app on top — stop listening like Gemini/ChatGPT
        if (listeningRef.current) {
          listeningRef.current = false;
          setRecording(false);
          void stopRecording().catch(() => undefined);
        }
        if (vadTimer.current) {
          clearInterval(vadTimer.current);
          vadTimer.current = null;
        }
      }
    });
    return () => {
      sub.remove();
      clientRef.current?.close();
      try {
        deactivateKeepAwake();
      } catch {
        /* ignore */
      }
      if (vadTimer.current) clearInterval(vadTimer.current);
    };
  }, [connect]);

  useEffect(() => {
    Animated.loop(
      Animated.sequence([
        Animated.timing(pulse, { toValue: 1.08, duration: 900, useNativeDriver: true }),
        Animated.timing(pulse, { toValue: 1, duration: 900, useNativeDriver: true }),
      ])
    ).start();
  }, [pulse]);

  const finalizeUtterance = useCallback(async () => {
    if (!listeningRef.current) return;
    listeningRef.current = false;
    setRecording(false);
    if (vadTimer.current) {
      clearInterval(vadTimer.current);
      vadTimer.current = null;
    }
    try {
      const clip = await stopRecording();
      try {
        deactivateKeepAwake();
      } catch {
        /* ignore */
      }
      if (!clip) return;
      clientRef.current?.sendUtterance(clip.base64, clip.format);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Send failed");
    }
  }, []);

  const beginListen = useCallback(async () => {
    if (!connected || listeningRef.current) return;
    if (["thinking", "speaking", "transcribing"].includes(phaseRef.current)) return;
    setError(null);
    setActionNote(null);
    listeningRef.current = true;
    setRecording(true);
    setPhase("listening");
    try {
      await activateKeepAwakeAsync();
    } catch {
      /* optional */
    }
    try {
      await startRecording();
      Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium);
    } catch (e) {
      listeningRef.current = false;
      setRecording(false);
      setError(e instanceof Error ? e.message : "Mic failed");
      return;
    }

    let heardSpeech = false;
    let silenceStarted: number | null = null;
    const startedAt = Date.now();

    vadTimer.current = setInterval(() => {
      const m = getMetering();
      // Normalize roughly -160..0 to 0..1
      const norm = Math.max(0, Math.min(1, (m + 60) / 60));
      setLevel(norm);

      const speaking = m > SPEECH_THRESHOLD;
      if (speaking) {
        heardSpeech = true;
        silenceStarted = null;
      } else if (heardSpeech) {
        if (silenceStarted == null) silenceStarted = Date.now();
        if (Date.now() - silenceStarted >= SILENCE_MS) {
          void finalizeUtterance();
        }
      }

      if (Date.now() - startedAt >= MAX_UTTERANCE_MS) {
        void finalizeUtterance();
      }
    }, 120);
  }, [connected, finalizeUtterance]);

  // Auto speech detection loop
  useEffect(() => {
    if (!continuous || !connected) return;
    const tick = setInterval(() => {
      if (!continuousRef.current) return;
      if (!appActive) return;
      if (phaseRef.current !== "idle") return;
      if (listeningRef.current) return;
      if (isPlaybackBusy()) return;
      void beginListen();
    }, 700);
    return () => clearInterval(tick);
  }, [continuous, connected, beginListen, appActive]);

  const saveSettings = async () => {
    await AsyncStorage.setItem(STORAGE_URL, serverUrl.trim());
    await AsyncStorage.setItem(STORAGE_PRESET, preset);
    await AsyncStorage.setItem(STORAGE_LANG, language);
    await AsyncStorage.setItem(STORAGE_CONT, continuous ? "1" : "0");
    await AsyncStorage.setItem(STORAGE_SPEAK, autoSpeak ? "1" : "0");
    await AsyncStorage.setItem(STORAGE_TEMP, String(temperature));
    await AsyncStorage.setItem(STORAGE_TOKENS, String(maxTokens));
    await connect(serverUrl.trim());
    setTimeout(pushConfig, 400);
    setShowSettings(false);
  };

  const onPressInMic = async () => {
    if (continuous) return; // auto mode owns mic
    await beginListen();
  };

  const onPressOutMic = async () => {
    if (continuous) return;
    await finalizeUtterance();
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

  const ta = language === "ta";
  const orbActive = recording || phase === "listening" || phase === "speaking";

  return (
    <View style={styles.root}>
      <LinearGradient colors={["#0B0D10", "#101826", "#0B0D10"]} style={StyleSheet.absoluteFill} />
      <SafeAreaView style={styles.safe}>
        <StatusBar style="light" />

        <View style={styles.topBar}>
          <View>
            <Text style={styles.brand}>Local Voice</Text>
            <Text style={styles.meta}>
              {ta ? "தமிழ்" : "English"} · {modeLabel}
              {model ? ` · ${model}` : ""}
            </Text>
          </View>
          <Pressable
            onPress={() => setShowSettings((v) => !v)}
            style={[styles.chipBtn, showSettings && styles.chipBtnOn]}
          >
            <Text style={styles.chipBtnText}>{showSettings ? (ta ? "மூடு" : "Close") : ta ? "அமைப்புகள்" : "Settings"}</Text>
          </Pressable>
        </View>

        {showSettings ? (
          <ScrollView style={styles.settings} contentContainerStyle={{ gap: 14, paddingBottom: 24 }}>
            <Text style={styles.label}>{ta ? "சேவையகம்" : "Server URL"}</Text>
            <TextInput
              style={styles.input}
              value={serverUrl}
              onChangeText={setServerUrl}
              autoCapitalize="none"
              autoCorrect={false}
              placeholderTextColor={colors.textDim}
              placeholder="http://192.168.x.x:8787"
            />

            <Text style={styles.label}>{ta ? "மொழி" : "Language"}</Text>
            <View style={styles.row}>
              {(["en", "ta"] as const).map((code) => (
                <Pressable
                  key={code}
                  onPress={() => setLanguage(code)}
                  style={[styles.seg, language === code && styles.segOn]}
                >
                  <Text style={[styles.segText, language === code && styles.segTextOn]}>
                    {code === "ta" ? "தமிழ்" : "English"}
                  </Text>
                </Pressable>
              ))}
            </View>

            <Text style={styles.label}>{ta ? "மாதிரி தரம்" : "Model quality"}</Text>
            <View style={styles.row}>
              {(
                [
                  { id: "fast", label: ta ? "வேகமான" : "Fast" },
                  { id: "balanced", label: ta ? "சமநிலை" : "Balanced" },
                  { id: "quality", label: ta ? "சிறந்தது" : "Best" },
                ] as const
              ).map((p) => (
                <Pressable
                  key={p.id}
                  onPress={() => setPreset(p.id)}
                  style={[styles.seg, preset === p.id && styles.segOn]}
                >
                  <Text style={[styles.segText, preset === p.id && styles.segTextOn]}>{p.label}</Text>
                </Pressable>
              ))}
            </View>
            <Text style={styles.hint}>
              {ta
                ? "தமிழுக்கு Best → Aya 8B. English Best → Qwen 14B."
                : "Tamil Best uses Aya 8B. English Best uses Qwen 14B."}
            </Text>

            <View style={styles.switchRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.label}>{ta ? "தானியங்கி பேச்சு" : "Auto speech detection"}</Text>
                <Text style={styles.hint}>
                  {ta
                    ? "பேசினால் தானாக கேட்கும்; அமைதியில் அனுப்பும்"
                    : "Listens automatically; sends after you pause"}
                </Text>
              </View>
              <Switch
                value={continuous}
                onValueChange={setContinuous}
                trackColor={{ false: colors.stroke, true: colors.accent }}
              />
            </View>

            <View style={styles.switchRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.label}>{ta ? "குரல் பதில்" : "Speak replies"}</Text>
                <Text style={styles.hint}>
                  {ta ? "உதவியாளர் பதிலைச் சத்தமாக வாசிக்கும்" : "Read assistant replies aloud"}
                </Text>
              </View>
              <Switch
                value={autoSpeak}
                onValueChange={setAutoSpeak}
                trackColor={{ false: colors.stroke, true: colors.accent }}
              />
            </View>

            <Text style={styles.label}>
              {ta ? "படைப்பாற்றல்" : "Creativity"} ({temperature.toFixed(1)})
            </Text>
            <View style={styles.row}>
              {[0.2, 0.5, 0.7, 1.0].map((t) => (
                <Pressable
                  key={t}
                  onPress={() => setTemperature(t)}
                  style={[styles.seg, Math.abs(temperature - t) < 0.01 && styles.segOn]}
                >
                  <Text
                    style={[
                      styles.segText,
                      Math.abs(temperature - t) < 0.01 && styles.segTextOn,
                    ]}
                  >
                    {t.toFixed(1)}
                  </Text>
                </Pressable>
              ))}
            </View>

            <Text style={styles.label}>
              {ta ? "பதில் நீளம்" : "Reply length"} ({maxTokens})
            </Text>
            <View style={styles.row}>
              {[256, 512, 768, 1024].map((n) => (
                <Pressable
                  key={n}
                  onPress={() => setMaxTokens(n)}
                  style={[styles.seg, maxTokens === n && styles.segOn]}
                >
                  <Text style={[styles.segText, maxTokens === n && styles.segTextOn]}>{n}</Text>
                </Pressable>
              ))}
            </View>
            <Text style={styles.hint}>
              {ta
                ? "மொபைல் செயல்கள்: அழைப்பு, WhatsApp, SMS, உலாவி, மின்னஞ்சல், தொடர்புகள், குறிப்புகள், வரைபடம்"
                : "Phone actions: call, WhatsApp, SMS, browser, email, contacts, notes, maps"}
            </Text>

            <View style={styles.row}>
              <Pressable style={styles.primary} onPress={saveSettings}>
                <Text style={styles.primaryText}>{ta ? "சேமித்து இணை" : "Save & reconnect"}</Text>
              </Pressable>
              <Pressable
                style={styles.secondary}
                onPress={() => clientRef.current?.clearHistory()}
              >
                <Text style={styles.secondaryText}>{ta ? "அழி" : "Clear"}</Text>
              </Pressable>
            </View>
          </ScrollView>
        ) : (
          <>
            <ScrollView style={styles.chat} contentContainerStyle={styles.chatContent}>
              {lines.length === 0 ? (
                <View style={styles.empty}>
                  <Text style={styles.emptyTitle}>
                    {ta ? "பேசுங்கள் அல்லது தட்டச்சு செய்யுங்கள்" : "Speak or type"}
                  </Text>
                  <Text style={styles.emptyBody}>
                    {ta
                      ? "அழைப்பு, WhatsApp, உலாவி, மின்னஞ்சல், தொடர்புகள் — கேளுங்கள், நான் திறப்பேன்."
                      : "Ask me to call, open WhatsApp, browse, email, contacts, notes, maps…"}
                  </Text>
                </View>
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
                      {line.role === "user" ? (ta ? "நீங்கள்" : "You") : ta ? "உதவியாளர்" : "Assistant"}
                    </Text>
                    <Text style={styles.bubbleText}>{line.text}</Text>
                  </View>
                ))
              )}
              {phase !== "idle" && phase !== "listening" ? (
                <View style={styles.phaseRow}>
                  <ActivityIndicator color={colors.accent} />
                  <Text style={styles.phaseText}>{phase}</Text>
                </View>
              ) : null}
              {actionNote ? <Text style={styles.actionNote}>{actionNote}</Text> : null}
              {error ? <Text style={styles.error}>{error}</Text> : null}
            </ScrollView>

            <View style={styles.composer}>
              <TextInput
                style={styles.textBox}
                value={draft}
                onChangeText={setDraft}
                placeholder={ta ? "செய்தி எழுதுங்கள்…" : "Message…"}
                placeholderTextColor={colors.textDim}
                onSubmitEditing={sendText}
                returnKeyType="send"
              />
              <Pressable style={styles.sendBtn} onPress={sendText}>
                <Text style={styles.sendBtnText}>{ta ? "அனுப்பு" : "Send"}</Text>
              </Pressable>
            </View>

            <View style={styles.orbWrap}>
              <Animated.View
                style={[
                  styles.orbGlow,
                  {
                    transform: [{ scale: orbActive ? pulse : 1 }],
                    opacity: orbActive ? 0.9 : 0.35,
                  },
                ]}
              />
              <Pressable
                onPressIn={onPressInMic}
                onPressOut={onPressOutMic}
                onPress={() => {
                  if (continuous) {
                    if (listeningRef.current) void finalizeUtterance();
                    else void beginListen();
                  }
                }}
                style={[
                  styles.orb,
                  recording && styles.orbLive,
                  !connected && styles.orbDisabled,
                ]}
              >
                <View style={[styles.levelBar, { height: 8 + level * 36 }]} />
                <Text style={styles.orbText}>
                  {recording
                    ? ta
                      ? "கேட்கிறது…"
                      : "Listening…"
                    : continuous
                      ? ta
                        ? "தயார்"
                        : "Ready"
                      : ta
                        ? "அழுத்தி பேசுங்கள்"
                        : "Hold to talk"}
                </Text>
              </Pressable>
              <Text style={styles.footerHint}>
                {connected
                  ? continuous
                    ? ta
                      ? "தானியங்கி கேட்டல் இயக்கம்"
                      : "Auto-listen on"
                    : ta
                      ? `நிலை: ${phase}`
                      : `Phase: ${phase}`
                  : ta
                    ? "Mac உடன் இணைக்கவும்"
                    : "Connect to Mac backend"}
              </Text>
            </View>
          </>
        )}
      </SafeAreaView>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  safe: { flex: 1 },
  topBar: {
    paddingHorizontal: 20,
    paddingTop: 8,
    paddingBottom: 12,
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  brand: {
    color: colors.text,
    fontSize: 30,
    fontWeight: "700",
    letterSpacing: -0.8,
  },
  meta: { color: colors.textMuted, marginTop: 4, fontSize: 13 },
  chipBtn: {
    borderWidth: 1,
    borderColor: colors.stroke,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 999,
    backgroundColor: colors.bgSoft,
  },
  chipBtnOn: { backgroundColor: colors.accentSoft, borderColor: colors.accent },
  chipBtnText: { color: colors.text, fontWeight: "600", fontSize: 13 },
  settings: { paddingHorizontal: 20, flex: 1 },
  label: { color: colors.textMuted, fontSize: 13, fontWeight: "700" },
  hint: { color: colors.textDim, fontSize: 12, lineHeight: 18 },
  input: {
    backgroundColor: colors.bgSoft,
    color: colors.text,
    borderRadius: 14,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderWidth: 1,
    borderColor: colors.stroke,
  },
  row: { flexDirection: "row", flexWrap: "wrap", gap: 8, alignItems: "center" },
  seg: {
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderRadius: 12,
    backgroundColor: colors.bgSoft,
    borderWidth: 1,
    borderColor: colors.stroke,
  },
  segOn: { backgroundColor: colors.accent, borderColor: colors.accent },
  segText: { color: colors.textMuted, fontWeight: "600" },
  segTextOn: { color: "#fff" },
  switchRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    backgroundColor: colors.bgElevated,
    borderRadius: 16,
    padding: 14,
    borderWidth: 1,
    borderColor: colors.stroke,
  },
  primary: {
    backgroundColor: colors.accent,
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: 12,
  },
  primaryText: { color: "#fff", fontWeight: "700" },
  secondary: {
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.stroke,
  },
  secondaryText: { color: colors.text, fontWeight: "600" },
  chat: { flex: 1 },
  chatContent: { paddingHorizontal: 20, paddingBottom: 12, gap: 12 },
  empty: { marginTop: 40, gap: 10 },
  emptyTitle: { color: colors.text, fontSize: 22, fontWeight: "700" },
  emptyBody: { color: colors.textMuted, fontSize: 15, lineHeight: 22 },
  bubble: { borderRadius: 18, padding: 14, maxWidth: "92%" },
  userBubble: { alignSelf: "flex-end", backgroundColor: colors.userBubble },
  assistantBubble: {
    alignSelf: "flex-start",
    backgroundColor: colors.assistantBubble,
    borderWidth: 1,
    borderColor: colors.stroke,
  },
  bubbleRole: {
    color: colors.textDim,
    fontSize: 11,
    fontWeight: "700",
    marginBottom: 4,
    letterSpacing: 0.5,
    textTransform: "uppercase",
  },
  bubbleText: { color: colors.text, fontSize: 16, lineHeight: 23 },
  phaseRow: { flexDirection: "row", alignItems: "center", gap: 8 },
  phaseText: { color: colors.accent, textTransform: "capitalize" },
  actionNote: { color: colors.good, fontWeight: "600" },
  error: { color: colors.danger },
  composer: {
    flexDirection: "row",
    gap: 8,
    paddingHorizontal: 16,
    alignItems: "center",
  },
  textBox: {
    flex: 1,
    backgroundColor: colors.bgSoft,
    color: colors.text,
    borderRadius: 16,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderWidth: 1,
    borderColor: colors.stroke,
  },
  sendBtn: {
    backgroundColor: colors.good,
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: 14,
  },
  sendBtnText: { color: "#062416", fontWeight: "800" },
  orbWrap: { alignItems: "center", paddingTop: 10, paddingBottom: 18 },
  orbGlow: {
    position: "absolute",
    width: 210,
    height: 210,
    borderRadius: 105,
    backgroundColor: colors.orbGlow,
    top: 8,
  },
  orb: {
    width: 168,
    height: 168,
    borderRadius: 84,
    backgroundColor: colors.accent,
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
  orbLive: { backgroundColor: colors.danger },
  orbDisabled: { opacity: 0.4 },
  levelBar: {
    width: 28,
    borderRadius: 8,
    backgroundColor: "rgba(255,255,255,0.85)",
  },
  orbText: { color: "#fff", fontWeight: "800", fontSize: 15 },
  footerHint: { marginTop: 12, color: colors.textDim, fontSize: 13 },
});
