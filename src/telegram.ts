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

export function initTelegram(): TelegramContext {
  if (cached) return cached;

  const webApp = window.Telegram?.WebApp;
  const initData = webApp?.initData ?? '';
  const insideTelegram = Boolean(webApp && initData);
  const user = webApp?.initDataUnsafe?.user ?? null;

  // Вне Telegram (обычный браузер) мост сообщает версию 6.0 и ругается в консоль
  // на методы новых версий, поэтому оформление окна трогаем только внутри клиента.
  if (webApp && insideTelegram) {
    try {
      webApp.ready();
      webApp.expand();
      if (supports(webApp, '6.1')) {
        webApp.setHeaderColor?.('#17212b');
        webApp.setBackgroundColor?.('#0e1621');
      }
      if (supports(webApp, '7.10')) webApp.setBottomBarColor?.('#17212b');
      if (supports(webApp, '7.7')) webApp.disableVerticalSwipes?.();
    } catch {
      // Старая версия Telegram — продолжаем в обычном режиме.
    }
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
