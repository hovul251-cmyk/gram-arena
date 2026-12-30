import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  Boxes,
  MessageCircle,
  RefreshCw,
  ServerOff,
  Swords,
  UserRound,
  Wallet,
  WifiOff,
} from 'lucide-react';
import {
  ApiError,
  api,
  errorMessage,
  loadRuntimeConfig,
  hasApiBaseUrl,
} from './api';
import { formatMoney } from './format';
import { initTelegram } from './telegram';
import type {
  AppConfig,
  Arena,
  ArenasResponse,
  Currency,
  GuestProfile,
  Invoice,
  JoinArenaResponse,
  MeResponse,
  WithdrawalResponse,
} from './types';
import { ArenaWheelScreen } from './components/ArenaWheelScreen';
import { AdminPanel } from './components/AdminPanel';
import { ArenasTab } from './components/ArenasTab';
import { CasesTab } from './components/CasesTab';
import { ChatTab } from './components/ChatTab';
import { ProfileTab } from './components/ProfileTab';
import { Snowfall } from './components/Snowfall';
import { WalletSheet } from './components/WalletSheet';

type Tab = 'battles' | 'cases' | 'chat' | 'profile';
type Phase = 'loading' | 'no-backend' | 'error' | 'ready';
type ToastKind = 'info' | 'success' | 'error';
type Toast = { id: number; text: string; kind: ToastKind };

type BootResult =
  | { kind: 'no-backend' }
  | { kind: 'error'; message: string }
  | {
      kind: 'ready';
      config: AppConfig;
      token: string;
      me: MeResponse;
      arenas: ArenasResponse;
    };

const TOKEN_KEY = 'arena:auth-token';
const CURRENCY_KEY = 'arena:display-currency';

const TAB_SUBTITLE: Record<Tab, string> = {
  battles: 'PvP-батлы',
  cases: 'Кейсы',
  chat: 'Чат',
  profile: 'Профиль',
};

function readStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

function writeStoredToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {
    // Приватный режим: сессия проживёт до закрытия вкладки.
  }
}

function removeStoredToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    // ignore
  }
}

function readStoredCurrency(): Currency {
  try {
    const saved = localStorage.getItem(CURRENCY_KEY);
    if (saved === 'USDT' || saved === 'RUB' || saved === 'STARS') return saved;
  } catch {
    // ignore
  }
  return 'USDT';
}

function isUnauthorized(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

/** Однократное подключение: конфиг → сессия (гостевая или Telegram) → профиль и арены. */
async function doBoot(forceConfig: boolean): Promise<BootResult> {
  const base = await loadRuntimeConfig(forceConfig);
  if (!base && !hasApiBaseUrl()) {
    return { kind: 'no-backend' };
  }

  try {
    const cfg = await api.getConfig();
    const tg = initTelegram();
    const stored = readStoredToken();

    let activeToken: string | null = null;
    let meData: MeResponse | null = null;

    if (stored) {
      try {
        meData = await api.getMe(stored);
        activeToken = stored;
      } catch (error) {
        if (isUnauthorized(error)) removeStoredToken();
        else throw error;
      }
    }

    if (!activeToken && tg.initData && cfg.telegram_auth_enabled) {
      try {
        const res = await api.authTelegram(tg.initData, null);
        activeToken = res.token;
        writeStoredToken(activeToken);
      } catch (error) {
        if (!isUnauthorized(error)) throw error;
        // initData просрочен или не прошёл проверку — продолжаем как гость.
      }
    }

    if (!activeToken) {
      const profile: GuestProfile = tg.user
        ? {
            first_name: tg.user.first_name,
            last_name: tg.user.last_name ?? null,
            username: tg.user.username ?? null,
            photo_url: tg.user.photo_url ?? null,
          }
        : {};
      const res = await api.authGuest(profile);
      activeToken = res.token;
      writeStoredToken(activeToken);
    }

    // Если бот уже настроен, привязываем гостевой аккаунт к Telegram без потери баланса.
    if (meData && !meData.user.telegram_linked && tg.initData && cfg.telegram_auth_enabled) {
      try {
        const res = await api.authTelegram(tg.initData, activeToken);
        activeToken = res.token;
        writeStoredToken(activeToken);
        meData = null;
      } catch (error) {
        if (!isUnauthorized(error)) throw error;
      }
    }

    if (!activeToken) {
      return { kind: 'error', message: 'Не удалось создать сессию. Попробуйте ещё раз.' };
    }
    const sessionToken: string = activeToken;

    const [finalMe, finalArenas] = await Promise.all([
      meData ?? api.getMe(sessionToken),
      api.getArenas(sessionToken),
    ]);

    return {
      kind: 'ready',
      config: cfg,
      token: sessionToken,
      me: finalMe,
      arenas: finalArenas,
    };
  } catch (error) {
    return {
      kind: 'error',
      message: errorMessage(
        error,
        'Не удалось подключиться к серверу. Проверьте интернет и попробуйте ещё раз.',
      ),
    };
  }
}

// StrictMode в dev запускает эффекты дважды: общий promise не даёт создать двух гостей.
let bootPromise: Promise<BootResult> | null = null;

function performBoot(forceConfig: boolean): Promise<BootResult> {
  if (!bootPromise) {
    bootPromise = doBoot(forceConfig).finally(() => {
      bootPromise = null;
    });
  }
  return bootPromise;
}

function SplashScreen() {
  return (
    <div className="app-shell boot-shell">
      <Snowfall />
      <div className="boot-screen">
        <div className="brand-mark brand-mark-lg" aria-hidden="true">
          <Swords size={26} strokeWidth={2.3} />
        </div>
        <h1>Arena</h1>
        <p>Загружаем арены…</p>
        <span className="spinner spinner-lg" aria-hidden="true" />
      </div>
    </div>
  );
}

function BootScreen({
  icon,
  title,
  text,
  actionLabel,
  onAction,
}: {
  icon: ReactNode;
  title: string;
  text: string;
  actionLabel: string;
  onAction: () => void;
}) {
  return (
    <div className="app-shell boot-shell">
      <Snowfall />
      <div className="boot-screen">
        <div className="boot-icon" aria-hidden="true">
          {icon}
        </div>
        <h1>{title}</h1>
        <p>{text}</p>
        <button type="button" className="btn btn-secondary" onClick={onAction}>
          <RefreshCw size={16} />
          {actionLabel}
        </button>
      </div>
    </div>
  );
}

export default function App() {
  const [phase, setPhase] = useState<Phase>('loading');
  const [bootNonce, setBootNonce] = useState(0);
  const [bootError, setBootError] = useState<string | null>(null);

  const [config, setConfig] = useState<AppConfig | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [me, setMe] = useState<MeResponse | null>(null);
  const [arenas, setArenas] = useState<ArenasResponse | null>(null);

  const [tab, setTab] = useState<Tab>('battles');
  const [currency, setCurrency] = useState<Currency>(() => readStoredCurrency());

  const [walletOpen, setWalletOpen] = useState(false);
  const [wheelArenaId, setWheelArenaId] = useState<number | null>(null);
  const [wheelArena, setWheelArena] = useState<Arena | null>(null);
  /** id завершённой арены, для которой уже запросили свежий список (следующий раунд). */
  const finishedWheelRef = useRef<number | null>(null);
  /** Смещение часов клиента относительно сервера (мс) — для честного отсчёта. */
  const [serverOffsetMs, setServerOffsetMs] = useState(0);
  const [invoice, setInvoiceState] = useState<Invoice | null>(null);
  const invoiceRef = useRef<Invoice | null>(null);

  const [arenasRefreshing, setArenasRefreshing] = useState(false);
  const [meRefreshing, setMeRefreshing] = useState(false);

  const [toast, setToast] = useState<Toast | null>(null);
  const toastTimer = useRef<number | null>(null);

  const showToast = useCallback((text: string, kind: ToastKind = 'info') => {
    setToast({ id: Date.now(), text, kind });
    if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => {
      setToast(null);
      toastTimer.current = null;
    }, 3800);
  }, []);

  useEffect(
    () => () => {
      if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    },
    [],
  );

  const updateInvoice = useCallback((next: Invoice | null) => {
    invoiceRef.current = next;
    setInvoiceState(next);
  }, []);

  const handleAuthExpired = useCallback(() => {
    removeStoredToken();
    setToken(null);
    setBootNonce((value) => value + 1);
  }, []);

  const handleApiFailure = useCallback(
    (error: unknown) => {
      if (isUnauthorized(error)) handleAuthExpired();
    },
    [handleAuthExpired],
  );

  // Первичная загрузка и переподключение при истёкшей сессии.
  useEffect(() => {
    let cancelled = false;
    setPhase((prev) => (prev === 'ready' ? 'ready' : 'loading'));
    setBootError(null);

    void performBoot(bootNonce > 0).then((bootResult) => {
      if (cancelled) return;
      if (bootResult.kind === 'no-backend') {
        setPhase('no-backend');
        return;
      }
      if (bootResult.kind === 'error') {
        setBootError(bootResult.message);
        setPhase('error');
        return;
      }
      setConfig(bootResult.config);
      setToken(bootResult.token);
      setMe(bootResult.me);
      setArenas(bootResult.arenas);
      setServerOffsetMs(Date.parse(bootResult.arenas.server_time) - Date.now());
      invoiceRef.current = null;
      setInvoiceState(null);
      setPhase('ready');
    });

    return () => {
      cancelled = true;
    };
  }, [bootNonce]);

  const refreshMe = useCallback(
    async (silent = true): Promise<void> => {
      if (!token) return;
      if (!silent) setMeRefreshing(true);
      try {
        const data = await api.getMe(token);
        setMe(data);
      } catch (error) {
        if (isUnauthorized(error)) {
          handleAuthExpired();
          return;
        }
        if (!silent) showToast(errorMessage(error), 'error');
      } finally {
        if (!silent) setMeRefreshing(false);
      }
    },
    [token, handleAuthExpired, showToast],
  );

  const refreshArenas = useCallback(
    async (silent = true): Promise<ArenasResponse | null> => {
      if (!token) return null;
      if (!silent) setArenasRefreshing(true);
      try {
        const data = await api.getArenas(token);
        setArenas(data);
        setServerOffsetMs(Date.parse(data.server_time) - Date.now());
        return data;
      } catch (error) {
        if (isUnauthorized(error)) {
          handleAuthExpired();
          return null;
        }
        if (!silent) showToast(errorMessage(error), 'error');
        return null;
      } finally {
        if (!silent) setArenasRefreshing(false);
      }
    },
    [token, handleAuthExpired, showToast],
  );

  /** Тихий запрос списка, когда таймер раунда на карточке дошёл до нуля. */
  const handleRoundDue = useCallback(() => {
    void refreshArenas(true);
  }, [refreshArenas]);

  // Тихое обновление, пока приложение открыто: новые игроки в аренах и статусы платежей.
  useEffect(() => {
    if (phase !== 'ready' || !token) return;

    const refreshVisible = () => {
      if (document.visibilityState !== 'visible') return;
      void refreshArenas(true);
      void refreshMe(true);
    };
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refreshArenas(true);
    }, 8000);

    window.addEventListener('focus', refreshVisible);
    document.addEventListener('visibilitychange', refreshVisible);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', refreshVisible);
      document.removeEventListener('visibilitychange', refreshVisible);
    };
  }, [phase, token, refreshArenas, refreshMe]);

  const applyInvoiceResult = useCallback(
    (updated: Invoice, balance: string) => {
      const current = invoiceRef.current;
      if (!current || current.id !== updated.id) return;
      invoiceRef.current = updated;
      setInvoiceState(updated);
      // balance из ответа check — всегда актуальный баланс с сервера
      // (в том числе если зачислился ранее выставленный счёт).
      setMe((prev) => (prev ? { ...prev, balance } : prev));
      if (updated.credited) {
        const creditedText = config
          ? formatMoney(updated.amount, currency, config.display_rates)
          : `${updated.amount} USDT`;
        showToast(`Баланс пополнен на ${creditedText}`, 'success');
        void refreshMe(true);
      }
    },
    [config, currency, refreshMe, showToast],
  );

  const checkInvoice = useCallback(
    async (invoiceId: string): Promise<void> => {
      if (!token) return;
      try {
        const res = await api.checkDeposit(token, invoiceId);
        applyInvoiceResult(res.invoice, res.balance);
      } catch (error) {
        handleApiFailure(error);
        throw error;
      }
    },
    [token, applyInvoiceResult, handleApiFailure],
  );

  // Опрос активного счёта: раз в 3 секунды, пока приложение на экране, и сразу при возврате.
  useEffect(() => {
    if (!token || !invoice || invoice.status !== 'active' || invoice.credited) return;
    const invoiceId = invoice.id;
    let stopped = false;

    const tick = async () => {
      if (document.visibilityState !== 'visible') return;
      try {
        const res = await api.checkDeposit(token, invoiceId);
        if (stopped) return;
        applyInvoiceResult(res.invoice, res.balance);
      } catch (error) {
        if (!stopped) handleApiFailure(error);
      }
    };

    const timer = window.setInterval(() => void tick(), 3000);
    const onVisible = () => {
      if (document.visibilityState === 'visible') void tick();
    };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('focus', onVisible);
    return () => {
      stopped = true;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('focus', onVisible);
    };
  }, [token, invoice, applyInvoiceResult, handleApiFailure]);

  const createDeposit = useCallback(
    async (amount: string): Promise<void> => {
      if (!token) {
        throw new ApiError('Сессия ещё не готова. Попробуйте ещё раз.', 401, 'unauthorized');
      }
      try {
        const res = await api.createDeposit(token, amount);
        invoiceRef.current = res.invoice;
        setInvoiceState(res.invoice);
        setMe((prev) => (prev ? { ...prev, balance: res.balance } : prev));
      } catch (error) {
        handleApiFailure(error);
        throw error;
      }
    },
    [token, handleApiFailure],
  );

  const handleJoin = useCallback(
    async (arenaId: number, stake: string): Promise<JoinArenaResponse> => {
      if (!token) {
        throw new ApiError('Сессия ещё не готова. Попробуйте ещё раз.', 401, 'unauthorized');
      }
      try {
        const res = await api.joinArena(token, arenaId, stake);
        setMe((prev) => (prev ? { ...prev, balance: res.balance } : prev));
        setArenas((prev) => {
          if (!prev) return prev;
          const open = prev.open
            .map((arena) => (arena.id === res.arena.id ? res.arena : arena))
            .filter((arena) => arena.status === 'waiting');
          // На сервере одна общая арена: свои арены сейчас не создаются.
          return { ...prev, open, can_create: false };
        });
        void refreshArenas(true);
        void refreshMe(true);
        return res;
      } catch (error) {
        handleApiFailure(error);
        throw error;
      }
    },
    [token, handleApiFailure, refreshArenas, refreshMe],
  );

  const openWheel = useCallback(
    (arenaId: number) => {
      const found = arenas?.open.find((arena) => arena.id === arenaId) ?? null;
      setWheelArena(found);
      setWheelArenaId(arenaId);
    },
    [arenas],
  );

  // Раунд завершён: пока колесо крутится, подтягиваем список — в нём уже следующий раунд.
  useEffect(() => {
    if (wheelArenaId === null || wheelArena?.id !== wheelArenaId) return;
    if (wheelArena.status !== 'finished') return;
    if (finishedWheelRef.current === wheelArena.id) return;
    finishedWheelRef.current = wheelArena.id;
    void refreshArenas(true);
  }, [wheelArena, wheelArenaId, refreshArenas]);

  const closeWheel = useCallback(() => {
    setWheelArenaId(null);
    setWheelArena(null);
    void refreshArenas(true);
    void refreshMe(true);
  }, [refreshArenas, refreshMe]);

  // Пока открыт экран колеса, опрашиваем арену чаще (каждые 2 секунды):
  // новые ставки, конец отсчёта и результат должны появляться без задержки.
  const refreshWheel = useCallback(async (): Promise<void> => {
    if (!token || wheelArenaId === null) return;
    try {
      const data = await api.getArena(token, wheelArenaId);
      setWheelArena(data.arena);
      setServerOffsetMs(Date.parse(data.server_time) - Date.now());
      setMe((prev) => (prev ? { ...prev, balance: data.balance } : prev));
      setArenas((prev) => {
        if (!prev) return prev;
        if (data.arena.status === 'waiting') {
          return {
            ...prev,
            open: prev.open.map((arena) => (arena.id === data.arena.id ? data.arena : arena)),
          };
        }
        const open = prev.open.filter((arena) => arena.id !== data.arena.id);
        const recent = [
          data.arena,
          ...prev.recent.filter((arena) => arena.id !== data.arena.id),
        ].slice(0, 8);
        return { ...prev, open, recent, can_create: false };
      });
    } catch (error) {
      if (isUnauthorized(error)) {
        handleAuthExpired();
        return;
      }
      if (error instanceof ApiError && error.status === 404) {
        showToast('Арена больше недоступна', 'error');
        setWheelArenaId(null);
        setWheelArena(null);
      }
    }
  }, [token, wheelArenaId, handleAuthExpired, showToast]);

  useEffect(() => {
    if (phase !== 'ready' || wheelArenaId === null) return;
    void refreshWheel();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refreshWheel();
    }, 2000);
    const onVisible = () => {
      if (document.visibilityState === 'visible') void refreshWheel();
    };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('focus', onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('focus', onVisible);
    };
  }, [phase, wheelArenaId, refreshWheel]);

  const handleWheelJoin = useCallback(
    async (arenaId: number, stake: string): Promise<JoinArenaResponse> => {
      const res = await handleJoin(arenaId, stake);
      setWheelArena(res.arena);
      return res;
    },
    [handleJoin],
  );

  const handleWheelRefresh = useCallback(() => {
    void refreshWheel();
  }, [refreshWheel]);

  const handleWheelRefreshMe = useCallback(() => {
    void refreshMe(true);
  }, [refreshMe]);

  // Кнопка «Забрать»/«Понятно» в итоге раунда: переходим в следующий раунд,
  // если он уже загружен, иначе обновляем список и открываем его.
  const handleWheelResultDone = useCallback(() => {
    const finishedId = wheelArenaId;
    const next = arenas?.open.find((arena) => arena.id !== finishedId) ?? null;
    if (next) {
      setWheelArena(next);
      setWheelArenaId(next.id);
      void refreshMe(true);
      return;
    }
    void (async () => {
      const board = await refreshArenas(true);
      const fresh = board?.open.find((arena) => arena.id !== finishedId) ?? null;
      if (fresh) {
        setWheelArena(fresh);
        setWheelArenaId(fresh.id);
      } else {
        setWheelArenaId(null);
        setWheelArena(null);
      }
      void refreshMe(true);
    })();
  }, [arenas, wheelArenaId, refreshArenas, refreshMe]);

type PendingWithdrawal = { amount: string; contact: string; requestId: string };

  const handleWithdrawal = useCallback(async (amount: string, contact: string): Promise<WithdrawalResponse> => {
    if (!token) throw new ApiError('Сессия ещё не готова.', 401, 'unauthorized');
    const key = 'arena:pending-withdrawal';
    const pending = (() : PendingWithdrawal | null => {
      try { return JSON.parse(localStorage.getItem(key) ?? 'null') as PendingWithdrawal | null; } catch { return null; }
    })();
    const operation = pending && pending.amount === amount && pending.contact === contact
      ? pending : { amount, contact, requestId: crypto.randomUUID() };
    localStorage.setItem(key, JSON.stringify(operation));
    let response: WithdrawalResponse;
    try {
      response = await api.requestWithdrawal(token, amount, contact, operation.requestId);
    } catch (error) {
      // Явный отказ сервера (проверка, лимиты, недостаточно средств) — заявка не создана,
      // можно безопасно начинать новую. Сетевой сбой оставляет request_id для повтора.
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        localStorage.removeItem(key);
      }
      throw error;
    }
    localStorage.removeItem(key);
    setMe((prev) => prev ? { ...prev, balance: response.balance } : prev);
    void refreshMe(true);
    return response;
  }, [token, refreshMe]);

  const openWallet = useCallback(() => setWalletOpen(true), []);

  const applyBalance = useCallback((balance: string) => {
    setMe((prev) => (prev ? { ...prev, balance } : prev));
  }, []);

  const closeWallet = useCallback(() => {
    setWalletOpen(false);
    if (invoiceRef.current?.credited) updateInvoice(null);
  }, [updateInvoice]);

  const changeCurrency = (next: Currency) => {
    setCurrency(next);
    try {
      localStorage.setItem(CURRENCY_KEY, next);
    } catch {
      // Настройка просто не сохранится между визитами.
    }
  };

  const changeTab = (next: Tab) => {
    setTab(next);
    window.scrollTo({ top: 0, behavior: 'auto' });
  };

  if (phase === 'loading') {
    return <SplashScreen />;
  }

  if (phase === 'no-backend') {
    return (
      <BootScreen
        icon={<ServerOff size={30} />}
        title="Сервер ещё не подключён"
        text="Игровой сервер и база данных пока не настроены, поэтому арены и пополнения недоступны. Мы не показываем ненастоящие данные — всё появится сразу после запуска сервера."
        actionLabel="Проверить снова"
        onAction={() => setBootNonce((value) => value + 1)}
      />
    );
  }

  if (phase === 'error' || !config || !token || !me || !arenas) {
    return (
      <BootScreen
        icon={<WifiOff size={30} />}
        title="Не удалось подключиться"
        text={bootError ?? 'Сервер не ответил. Проверьте интернет и попробуйте ещё раз.'}
        actionLabel="Повторить"
        onAction={() => setBootNonce((value) => value + 1)}
      />
    );
  }

  const rates = config.display_rates;

  return (
    <div className="app-shell">
      <Snowfall />
      <header className="app-header">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            <Swords size={18} strokeWidth={2.3} />
          </div>
          <div className="brand-text">
            <h1>Arena</h1>
            <p>{TAB_SUBTITLE[tab]}</p>
          </div>
        </div>
        <button
          type="button"
          className="balance-chip"
          onClick={openWallet}
          aria-label={`Открыть кошелёк, баланс ${formatMoney(me.balance, currency, rates)}`}
        >
          <Wallet size={15} />
          <span>{formatMoney(me.balance, currency, rates)}</span>
        </button>
      </header>

      <main className="content">
        {tab === 'battles' && (
          <ArenasTab
            arenas={arenas}
            currency={currency}
            rates={rates}
            roundSeconds={config.arena_round_seconds}
            serverOffsetMs={serverOffsetMs}
            refreshing={arenasRefreshing}
            onRefresh={() => void refreshArenas(false)}
            onRoundDue={handleRoundDue}
            onOpenArena={openWheel}
          />
        )}

        {tab === 'cases' && (
          <CasesTab
            token={token}
            balance={me.balance}
            currency={currency}
            rates={rates}
            onBalance={applyBalance}
            onRefreshMe={() => void refreshMe(true)}
            onOpenWallet={openWallet}
            onToast={showToast}
            onApiFailure={handleApiFailure}
          />
        )}

        {tab === 'chat' && (
          <ChatTab token={token} onApiFailure={handleApiFailure} onToast={showToast} />
        )}

        {tab === 'profile' && (
          <>
          {me.is_admin && <AdminPanel token={token} onRefresh={() => void refreshMe(true)} />}
          <ProfileTab
            me={me}
            config={config}
            currency={currency}
            rates={rates}
            refreshing={meRefreshing}
            onChangeCurrency={changeCurrency}
            onOpenWallet={openWallet}
            onRefresh={() => void refreshMe(false)}
          />
          </>
        )}
      </main>

      <nav className="bottom-nav" aria-label="Разделы">
        <button
          type="button"
          className={tab === 'battles' ? 'nav-btn active' : 'nav-btn'}
          aria-current={tab === 'battles' ? 'page' : undefined}
          onClick={() => changeTab('battles')}
        >
          <Swords />
          <span>Батлы</span>
        </button>
        <button
          type="button"
          className={tab === 'cases' ? 'nav-btn active' : 'nav-btn'}
          aria-current={tab === 'cases' ? 'page' : undefined}
          onClick={() => changeTab('cases')}
        >
          <Boxes />
          <span>Кейсы</span>
        </button>
        <button
          type="button"
          className={tab === 'chat' ? 'nav-btn active' : 'nav-btn'}
          aria-current={tab === 'chat' ? 'page' : undefined}
          onClick={() => changeTab('chat')}
        >
          <MessageCircle />
          <span>Чат</span>
        </button>
        <button
          type="button"
          className={tab === 'profile' ? 'nav-btn active' : 'nav-btn'}
          aria-current={tab === 'profile' ? 'page' : undefined}
          onClick={() => changeTab('profile')}
        >
          <UserRound />
          <span>Профиль</span>
        </button>
      </nav>

      {walletOpen && (
        <WalletSheet
          config={config}
          me={me}
          token={token}
          currency={currency}
          rates={rates}
          invoice={invoice}
          onInvoiceChange={updateInvoice}
          onClose={closeWallet}
          onDeposit={createDeposit}
          onCheck={checkInvoice}
          onWithdrawal={handleWithdrawal}
          onBalance={applyBalance}
          onRefreshMe={() => void refreshMe(true)}
          onToast={showToast}
          onApiFailure={handleApiFailure}
        />
      )}

      {wheelArenaId !== null && wheelArena && wheelArena.id === wheelArenaId && (
        <ArenaWheelScreen
          key={wheelArena.id}
          arena={wheelArena}
          balance={me.balance}
          currency={currency}
          rates={rates}
          roundSeconds={config.arena_round_seconds}
          serverOffsetMs={serverOffsetMs}
          onClose={closeWheel}
          onResultDone={handleWheelResultDone}
          onJoin={handleWheelJoin}
          onOpenWallet={openWallet}
          onRefreshArenas={handleWheelRefresh}
          onRefreshMe={handleWheelRefreshMe}
        />
      )}

      {toast && (
        <div key={toast.id} className={`toast toast-${toast.kind}`} role="status" aria-live="polite">
          {toast.text}
        </div>
      )}
    </div>
  );
}
