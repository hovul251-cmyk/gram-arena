export type TelegramUser = {
  id: number;
  first_name: string;
  last_name?: string;
  username?: string;
  photo_url?: string;
};

type TelegramWebApp = {
  initData?: string;
  initDataUnsafe?: { user?: TelegramUser };
  colorScheme?: 'light' | 'dark';
  themeParams?: Record<string, string>;
  onEvent?: (eventType: string, callback: () => void) => void;
  offEvent?: (eventType: string, callback: () => void) => void;
  ready: () => void;
  expand: () => void;
  isVersionAtLeast?: (version: string) => boolean;
  setHeaderColor?: (color: string) => void;
  setBackgroundColor?: (color: string) => void;
  setBottomBarColor?: (color: string) => void;
  disableVerticalSwipes?: () => void;
  openTelegramLink?: (url: string) => void;
  openLink?: (url: string) => void;
};

export type TelegramContext = {
  user: TelegramUser | null;
  initData: string;
  insideTelegram: boolean;
  openExternal: (url: string) => void;
};

declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp };
  }
}

let cached: TelegramContext | null = null;

function supports(webApp: TelegramWebApp, version: string): boolean {
  try {
    return typeof webApp.isVersionAtLeast === 'function' && webApp.isVersionAtLeast(version);
  } catch {
    return false;
  }
}

function syncTelegramTheme(webApp: TelegramWebApp | undefined): void {
  const dark = webApp?.colorScheme === 'dark';
  const params = webApp?.themeParams ?? {};
  const root = document.documentElement;
  root.dataset.telegramColorScheme = dark ? 'dark' : 'light';
  const defaults = dark
    ? { bg: '#0e1621', panel: '#17212b', secondary: '#1e2c3a', text: '#f5f7fa', subtext: '#8a9aa9', hint: '#6c7f8f' }
    : { bg: '#f4f4f5', panel: '#ffffff', secondary: '#f1f1f3', text: '#18212b', subtext: '#707579', hint: '#92979b' };
  const readColor = (key: string, fallback: string) => params[key] || fallback;
  root.style.setProperty('--bg', readColor('bg_color', defaults.bg));
  root.style.setProperty('--bg-elevated', readColor('secondary_bg_color', defaults.panel));
  root.style.setProperty('--bg-secondary', readColor('section_bg_color', defaults.secondary));
  root.style.setProperty('--text', readColor('text_color', defaults.text));
  root.style.setProperty('--subtext', readColor('subtitle_text_color', defaults.subtext));
  root.style.setProperty('--hint', readColor('hint_color', defaults.hint));
  root.style.setProperty('--accent', readColor('button_color', '#2aabee'));
  root.style.setProperty('--accent-soft', dark ? 'rgba(42,171,238,.16)' : 'rgba(42,171,238,.12)');
  root.style.setProperty('--line', dark ? 'rgba(255,255,255,.07)' : 'rgba(0,0,0,.07)');
  root.style.setProperty('--line-strong', dark ? 'rgba(255,255,255,.12)' : 'rgba(0,0,0,.12)');
  root.style.backgroundColor = defaults.bg;
  document.body.style.backgroundColor = defaults.bg;
  if (webApp && supports(webApp, '6.1')) {
    webApp.setHeaderColor?.(readColor('bg_color', defaults.bg));
    webApp.setBackgroundColor?.(readColor('bg_color', defaults.bg));
  }
  if (webApp && supports(webApp, '7.10')) {
    webApp.setBottomBarColor?.(readColor('bg_color', defaults.bg));
  }
}

export function initTelegram(): TelegramContext {
  if (cached) return cached;

  const webApp = window.Telegram?.WebApp;
  const initData = webApp?.initData ?? '';
  const insideTelegram = Boolean(webApp && initData);
  const user = webApp?.initDataUnsafe?.user ?? null;

  try {
    if (webApp && insideTelegram) {
      webApp.ready();
      webApp.expand();
    }
    syncTelegramTheme(webApp);
    if (webApp?.onEvent) {
      webApp.onEvent('themeChanged', () => syncTelegramTheme(webApp));
    }
  } catch {
    // Старая версия Telegram — продолжаем в обычном режиме.
  }

  cached = {
    user,
    initData,
    insideTelegram,
    openExternal: (url: string) => {
      if (insideTelegram && url.startsWith('https://t.me/') && webApp?.openTelegramLink) {
        try {
          webApp.openTelegramLink(url);
          return;
        } catch {
          // fallback ниже
        }
      }
      if (insideTelegram && webApp?.openLink) {
        try {
          webApp.openLink(url);
          return;
        } catch {
          // fallback ниже
        }
      }
      window.open(url, '_blank', 'noopener,noreferrer');
    },
  };

  return cached;
}
