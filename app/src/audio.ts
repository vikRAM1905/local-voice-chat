import {
  AudioModule,
  RecordingPresets,
  createAudioPlayer,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  type AudioRecorder,
} from "expo-audio";
import * as FileSystem from "expo-file-system/legacy";
import { Platform } from "react-native";

let recorder: AudioRecorder | null = null;

const RECORD_OPTS = {
  ...RecordingPresets.HIGH_QUALITY,
  isMeteringEnabled: true,
};

export async function prepareAudio() {
  await requestRecordingPermissionsAsync();
  await setAudioModeAsync({
    playsInSilentMode: true,
    allowsRecording: true,
    interruptionMode: "doNotMix",
    shouldPlayInBackground: false,
  });
}

export async function startRecording() {
  await prepareAudio();
  if (recorder) {
    try {
      await recorder.stop();
    } catch {
      /* ignore */
    }
    recorder = null;
  }

  recorder = new AudioModule.AudioRecorder(RECORD_OPTS);
  await recorder.prepareToRecordAsync(RECORD_OPTS);
  recorder.record();
}

export function getMetering(): number {
  if (!recorder) return -160;
  try {
    const status = recorder.getStatus();
    return typeof status.metering === "number" ? status.metering : -160;
  } catch {
    return -160;
  }
}

export function isRecordingNow(): boolean {
  return !!recorder?.isRecording;
}

export async function stopRecording(): Promise<{
  uri: string;
  base64: string;
  format: string;
} | null> {
  if (!recorder) return null;
  try {
    await recorder.stop();
  } catch {
    /* ignore */
  }
  const uri = recorder.uri;
  recorder = null;
  if (!uri) return null;

  const format = guessFormat(uri);
  let base64: string;
  if (Platform.OS === "web") {
    base64 = await fetchAsBase64(uri);
  } else {
    base64 = await FileSystem.readAsStringAsync(uri, {
      encoding: FileSystem.EncodingType.Base64,
    });
  }
  return { uri, base64, format };
}

function guessFormat(uri: string): string {
  const lower = uri.toLowerCase();
  if (lower.includes(".webm")) return "webm";
  if (lower.includes(".wav")) return "wav";
  if (lower.includes(".caf")) return "caf";
  if (lower.includes(".3gp")) return "3gp";
  return "m4a";
}

async function fetchAsBase64(uri: string): Promise<string> {
  const res = await fetch(uri);
  const buf = await res.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function pcmToWavBase64(
  pcmBase64: string,
  sampleRate: number,
  channels: number
): string {
  const pcm = Uint8Array.from(atob(pcmBase64), (c) => c.charCodeAt(0));
  const header = new ArrayBuffer(44);
  const view = new DataView(header);
  const dataSize = pcm.length;
  const writeStr = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, channels, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * channels * 2, true);
  view.setUint16(32, channels * 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, dataSize, true);

  const wav = new Uint8Array(44 + dataSize);
  wav.set(new Uint8Array(header), 0);
  wav.set(pcm, 44);

  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < wav.length; i += chunk) {
    binary += String.fromCharCode(...wav.subarray(i, i + chunk));
  }
  return btoa(binary);
}

const playQueue: Array<() => Promise<void>> = [];
let playing = false;

export function isPlaybackBusy(): boolean {
  return playing || playQueue.length > 0;
}

async function drainQueue() {
  if (playing) return;
  playing = true;
  while (playQueue.length) {
    const next = playQueue.shift();
    if (next) await next();
  }
  playing = false;
}

export function enqueuePcmPlayback(
  pcmBase64: string,
  sampleRate: number,
  channels = 1
) {
  playQueue.push(async () => {
    const wavB64 = pcmToWavBase64(pcmBase64, sampleRate, channels);
    const dataUri = `data:audio/wav;base64,${wavB64}`;
    const player = createAudioPlayer({ uri: dataUri });
    await new Promise<void>((resolve) => {
      const sub = player.addListener("playbackStatusUpdate", (status) => {
        if (status.didJustFinish) {
          sub.remove();
          try {
            player.release();
          } catch {
            /* ignore */
          }
          resolve();
        }
      });
      player.play();
      setTimeout(() => {
        try {
          sub.remove();
          player.release();
        } catch {
          /* ignore */
        }
        resolve();
      }, Math.max(3000, (pcmBase64.length / 2 / sampleRate) * 1000 + 2000));
    });
  });
  void drainQueue();
}
