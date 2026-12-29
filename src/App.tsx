import { useEffect, useState } from 'react';
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Boxes,
  ChevronRight,
  History,
  Lock,
  ShieldCheck,
  Swords,
  UserRound,
  Wallet,
  X,
} from 'lucide-react';
import { initTelegram, type TelegramUser } from './telegram';

type Tab = 'battles' | 'cases' | 'profile';
type Currency = 'USDT' | 'RUB' | 'STARS';

const CURRENCY_KEY = 'arena:display-currency';
const BALANCE_USDT = 0;

// Ориентировочные курсы только для отображения. Реальные расчёты идут в USDT.
const DISPLAY_RATES: Record<Exclude<Currency, 'USDT'>, number> = {
  RUB: 92, // ₽ за 1 USDT
  STARS: 100, // Stars за 1 USDT
};

const TAB_SUBTITLE: Record<Tab, string> = {
  battles: 'PvP-батлы',
  cases: 'Кейсы',
  profile: 'Профиль',
};

const CURRENCIES: { id: Currency; label: string }[] = [
  { id: 'USDT', label: 'USDT' },
  { id: 'RUB', label: '₽ Рубли' },
  { id: 'STARS', label: '★ Stars' },
];

function formatBalance(usdt: number, currency: Currency): string {
  if (currency === 'USDT') return `${usdt.toFixed(2)} USDT`;
  if (currency === 'RUB') return `${Math.round(usdt * DISPLAY_RATES.RUB)} ₽`;
  return `${Math.round(usdt * DISPLAY_RATES.STARS)} ⭐`;
}

export default function App() {
  const [tab, setTab] = useState<Tab>('battles');
  const [currency, setCurrency] = useState<Currency>('USDT');
  const [user, setUser] = useState<TelegramUser | null>(null);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const [walletOpen, setWalletOpen] = useState(false);

  useEffect(() => {
    try {
      const saved = localStorage.getItem(CURRENCY_KEY);
      if (saved === 'USDT' || saved === 'RUB' || saved === 'STARS') {
        setCurrency(saved);
      }
    } catch {
      // localStorage может быть недоступен в приватном режиме.
    }
    setUser(initTelegram());
  }, []);

  useEffect(() => {
    if (!walletOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setWalletOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [walletOpen]);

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

  const fullName = user
    ? [user.first_name, user.last_name].filter(Boolean).join(' ')
    : 'Гость';
  const initials = (fullName.trim().charAt(0) || '?').toUpperCase();
  const showAvatarPhoto = Boolean(user?.photo_url) && !avatarFailed;

  return (
    <div className="app-shell">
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
          onClick={() => setWalletOpen(true)}
          aria-label="Открыть кошелёк"
        >
          <Wallet size={15} />
          <span>{formatBalance(BALANCE_USDT, currency)}</span>
        </button>
      </header>

      <main className="content">
        {tab === 'battles' && (
          <>
            <div className="page-head">
              <div>
                <span className="eyebrow">PVP</span>
                <h2>Батлы</h2>
              </div>
              <span className="count-badge">0 активных</span>
            </div>

            <div className="card info-card">
              <div className="info-icon" aria-hidden="true">
                <Swords size={20} />
              </div>
              <div>
                <h3>Как работает батл</h3>
                <p>
                  Игроки объединяют ставки в общий банк. Чем больше ваша ставка,
                  тем выше шанс забрать банк после случайного розыгрыша.
                </p>
              </div>
            </div>

            <div className="card steps-card">
              <div className="step">
                <span className="step-num">1</span>
                <div>
                  <b>Ставка</b>
                  <span>Каждый участник вносит свою сумму в USDT.</span>
                </div>
              </div>
              <div className="step">
                <span className="step-num">2</span>
                <div>
                  <b>Общий банк</b>
                  <span>Ставки складываются в один призовой банк.</span>
                </div>
              </div>
              <div className="step">
                <span className="step-num">3</span>
                <div>
                  <b>Розыгрыш</b>
                  <span>Случайный исход определяет победителя. Шанс зависит от доли ставки.</span>
                </div>
              </div>
              <div className="fair-line">
                <ShieldCheck size={14} />
                <span>Результаты и баланс должны считаться на сервере.</span>
              </div>
            </div>

            <div className="empty-card">
              <div className="empty-icon" aria-hidden="true">
                <Swords size={24} />
              </div>
              <h3>Активных батлов нет</h3>
              <p>
                Открытые матчи появятся здесь после подключения игрового сервера
                и базы данных.
              </p>
            </div>
          </>
        )}

        {tab === 'cases' && (
          <>
            <div className="page-head">
              <div>
                <span className="eyebrow">НАГРАДЫ</span>
                <h2>Кейсы</h2>
              </div>
              <span className="count-badge">0 кейсов</span>
            </div>

            <div className="card info-card">
              <div className="info-icon info-icon-amber" aria-hidden="true">
                <Boxes size={20} />
              </div>
              <div>
                <h3>Случайный приз в USDT</h3>
                <p>
                  Открытие кейса спишет указанную стоимость и случайно выберет
                  один из призов. Список призов и шансы задаёт сервер.
                </p>
              </div>
            </div>

            <div className="empty-card">
              <div className="empty-icon" aria-hidden="true">
                <Boxes size={24} />
              </div>
              <h3>Кейсы ещё не настроены</h3>
              <p>
                Коллекция кейсов, цены и шансы появятся после подключения базы
                данных и серверной логики.
              </p>
            </div>
          </>
        )}

        {tab === 'profile' && (
          <>
            <div className="page-head">
              <div>
                <span className="eyebrow">АККАУНТ</span>
                <h2>Профиль</h2>
              </div>
            </div>

            <section className="profile-card" aria-label="Профиль пользователя">
              <div className="profile-cover" aria-hidden="true" />
              <div className="profile-body">
                <div className="avatar">
                  {showAvatarPhoto && user?.photo_url ? (
                    <img
                      src={user.photo_url}
                      alt=""
                      onError={() => setAvatarFailed(true)}
                    />
                  ) : (
                    <span>{initials}</span>
                  )}
                </div>
                <div className="profile-meta">
                  <h2>{fullName}</h2>
                  <p>
                    {user?.username
                      ? `@${user.username}`
                      : user
                        ? `Telegram ID ${user.id}`
                        : 'Сайт открыт вне Telegram'}
                  </p>
                </div>
              </div>
            </section>

            <section className="card balance-card" aria-label="Баланс">
              <span className="balance-label">Баланс</span>
              <div className="balance-value">{formatBalance(BALANCE_USDT, currency)}</div>
              <div className="balance-usdt">Все расчёты проходят в USDT</div>

              <div className="currency-block">
                <div className="currency-title">
                  <b>Валюта отображения</b>
                  <span>только для ориентира</span>
                </div>
                <div className="segmented" role="group" aria-label="Валюта отображения">
                  {CURRENCIES.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className={currency === item.id ? 'active' : ''}
                      aria-pressed={currency === item.id}
                      onClick={() => changeCurrency(item.id)}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
                <p className="hint">
                  Рубли и Stars показываются по ориентировочному курсу. Переключение
                  валюты не меняет баланс, ставки и выплаты — они остаются в USDT.
                </p>
              </div>
            </section>

            <div className="wallet-actions">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setWalletOpen(true)}
              >
                <ArrowDownToLine size={17} />
                Пополнить
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setWalletOpen(true)}
              >
                <ArrowUpFromLine size={17} />
                Вывести
              </button>
            </div>

            <div className="pay-note">
              <Lock size={14} />
              <span>
                Пополнение и вывод через Crypto Pay (USDT) станут доступны после
                подключения серверной части.
              </span>
            </div>

            <div className="section-title">
              <h3>История операций</h3>
            </div>
            <div className="empty-row">
              <div className="empty-row-icon" aria-hidden="true">
                <History size={17} />
              </div>
              <div>
                <b>Операций пока нет</b>
                <span>Здесь появятся пополнения, выводы и игровые начисления.</span>
              </div>
            </div>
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
          className={tab === 'profile' ? 'nav-btn active' : 'nav-btn'}
          aria-current={tab === 'profile' ? 'page' : undefined}
          onClick={() => changeTab('profile')}
        >
          <UserRound />
          <span>Профиль</span>
        </button>
      </nav>

      {walletOpen && (
        <div className="sheet-backdrop" onClick={() => setWalletOpen(false)}>
          <div
            className="sheet"
            role="dialog"
            aria-modal="true"
            aria-label="Кошелёк"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="sheet-handle" aria-hidden="true" />
            <div className="sheet-head">
              <h2>Кошелёк</h2>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setWalletOpen(false)}
                aria-label="Закрыть"
              >
                <X size={18} />
              </button>
            </div>

            <div className="sheet-balance">
              <span>Баланс</span>
              <b>{formatBalance(BALANCE_USDT, currency)}</b>
              <small>Все операции проводятся в USDT</small>
            </div>

            <div className="sheet-list">
              <div className="sheet-row">
                <div className="row-icon" aria-hidden="true">
                  <ArrowDownToLine size={17} />
                </div>
                <div>
                  <b>Пополнение</b>
                  <span>Crypto Pay • USDT</span>
                </div>
                <span className="status-badge">Не подключено</span>
              </div>
              <div className="sheet-row">
                <div className="row-icon" aria-hidden="true">
                  <ArrowUpFromLine size={17} />
                </div>
                <div>
                  <b>Вывод</b>
                  <span>Crypto Pay • USDT</span>
                </div>
                <span className="status-badge">Не подключено</span>
              </div>
            </div>

            <div className="sheet-note">
              <Lock size={14} />
              <p>
                Платёжный модуль Crypto Pay ещё не подключён. Пополнения и выводы
                недоступны: средства не списываются и не зачисляются.
              </p>
            </div>

            <button
              type="button"
              className="btn btn-secondary btn-block"
              onClick={() => setWalletOpen(false)}
            >
              Понятно
              <ChevronRight size={16} />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
