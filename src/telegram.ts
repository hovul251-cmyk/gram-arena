export type TelegramUser = {
  id: number;
  first_name: string;
  last_name?: string;
  username?: string;
  photo_url?: string;
};

type TelegramWebApp = {
  initDataUnsafe?: { user?: TelegramUser };
  ready: () => void;
  expand: () => void;
  setHeaderColor?: (color: string) => void;
  setBackgroundColor?: (color: string) => void;
  setBottomBarColor?: (color: string) => void;
  disableVerticalSwipes?: () => void;
};

declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp };
  }
}

/**
 * Инициализирует Telegram Mini App и возвращает пользователя из initDataUnsafe.
 * Эти данные используются только для отображения; для начислений и ставок
 * потребуется серверная проверка initData.
 */
export function initTelegram(): TelegramUser | null {
  const webApp = window.Telegram?.WebApp;
  if (!webApp) return null;

  try {
    webApp.ready();
    webApp.expand();
    webApp.setHeaderColor?.('#17212b');
    webApp.setBackgroundColor?.('#0e1621');
    webApp.setBottomBarColor?.('#17212b');
    webApp.disableVerticalSwipes?.();
  } catch {
    // Внешний браузер или устаревшая версия Telegram: интерфейс продолжит работать.
  }

  return webApp.initDataUnsafe?.user ?? null;
}
