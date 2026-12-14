import { Linking, Platform } from "react-native";
import * as IntentLauncher from "expo-intent-launcher";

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

const APP_PACKAGES: Record<string, string> = {
  whatsapp: "com.whatsapp",
  chrome: "com.android.chrome",
  browser: "com.android.chrome",
  gmail: "com.google.android.gm",
  messages: "com.samsung.android.messaging",
  phone: "com.samsung.android.dialer",
  contacts: "com.samsung.android.app.contacts",
  notes: "com.samsung.android.app.notes",
  maps: "com.google.android.apps.maps",
  youtube: "com.google.android.youtube",
  camera: "com.sec.android.app.camera",
  settings: "com.android.settings",
  calendar: "com.samsung.android.calendar",
  photos: "com.google.android.apps.photos",
};

function digits(n?: string): string {
  return (n || "").replace(/[^\d+]/g, "");
}

export async function executePhoneAction(action: PhoneAction): Promise<string> {
  const type = (action.type || "").toLowerCase();

  switch (type) {
    case "call": {
      const n = digits(action.number);
      if (!n) throw new Error("No phone number");
      await Linking.openURL(`tel:${n}`);
      return `Calling ${n}`;
    }
    case "sms": {
      const n = digits(action.number);
      if (!n) throw new Error("No phone number");
      const body = encodeURIComponent(action.body || "");
      await Linking.openURL(`sms:${n}${body ? `?body=${body}` : ""}`);
      return "Opening messages";
    }
    case "whatsapp": {
      const phone = digits(action.phone || action.number).replace(/^\+/, "");
      const text = encodeURIComponent(action.text || action.body || "");
      if (phone) {
        await Linking.openURL(`https://wa.me/${phone}${text ? `?text=${text}` : ""}`);
      } else {
        await openPackage("com.whatsapp");
      }
      return "Opening WhatsApp";
    }
    case "email": {
      const to = action.to || "";
      const subject = encodeURIComponent(action.subject || "");
      const body = encodeURIComponent(action.body || "");
      await Linking.openURL(`mailto:${to}?subject=${subject}&body=${body}`);
      return "Opening email";
    }
    case "browse": {
      let url = action.url || "https://www.google.com";
      if (!/^https?:\/\//i.test(url)) url = `https://${url}`;
      await Linking.openURL(url);
      return "Opening browser";
    }
    case "contacts": {
      if (Platform.OS === "android") {
        await IntentLauncher.startActivityAsync("android.intent.action.VIEW", {
          data: "content://contacts/people",
        });
      } else {
        await Linking.openURL("contacts://");
      }
      return "Opening contacts";
    }
    case "notes": {
      await openPackage(APP_PACKAGES.notes);
      return "Opening notes";
    }
    case "maps": {
      const q = encodeURIComponent(action.query || "");
      await Linking.openURL(`https://www.google.com/maps/search/?api=1&query=${q}`);
      return "Opening maps";
    }
    case "app": {
      const name = (action.name || "").toLowerCase();
      const pkg = APP_PACKAGES[name];
      if (pkg) {
        await openPackage(pkg);
        return `Opening ${name}`;
      }
      await Linking.openURL(`${name}://`);
      return `Opening ${name}`;
    }
    default:
      throw new Error(`Unknown action: ${type}`);
  }
}

async function openPackage(packageName: string) {
  if (Platform.OS !== "android") {
    throw new Error("App launch is Android-only in this build");
  }
  try {
    IntentLauncher.openApplication(packageName);
  } catch {
    await Linking.openURL(`market://details?id=${packageName}`);
  }
}
