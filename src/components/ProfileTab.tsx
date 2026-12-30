import { useEffect, useState } from 'react';
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Boxes,
  Gift,
  History,
  Info,
  Lock,
  RefreshCw,
  ShieldCheck,
  Swords,
  Trophy,
} from 'lucide-react';
import {
  CURRENCIES,
  formatDateTime,
  formatMoney,
  formatRate,
  signedMoney,
  usdtNumber,
} from '../format';
import type { AppConfig, Currency, DisplayRates, MeResponse, Transaction } from '../types';

type ProfileTabProps = {
  me: MeResponse;
  config: AppConfig;
  currency: Currency;
  rates: DisplayRates;
  refreshing: boolean;
  onChangeCurrency: (currency: Currency) => void;
  onOpenWallet: () => void;
  onRefresh: () => void;
};

function fullName(firstName: string, lastName: string | null): string {
  return [firstName, lastName].filter((part) => part && part.trim()).join(' ').trim() || 'Гость';
}

/** Процент комиссии без лишних нулей: 1 → «1», 1.5 → «1,5». */
function formatFeePercent(value: number): string {
  return new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(value);
}

function transactionIcon(kind: string) {
  if (kind === 'deposit') return <ArrowDownToLine size={17} />;
  if (kind === 'arena_win') return <Trophy size={17} />;
  if (kind === 'arena_entry') return <Swords size={17} />;
  if (kind === 'withdrawal_hold') return <ArrowUpFromLine size={17} />;
  if (kind === 'withdrawal_refund') return <ArrowDownToLine size={17} />;
  if (kind === 'case_open') return <Boxes size={17} />;
  if (kind === 'case_win') return <Gift size={17} />;
  if (kind === 'gift_deposit') return <Gift size={17} />;
  return <History size={17} />;
}

function TransactionRow({
  transaction,
  currency,
  rates,
}: {
  transaction: Transaction;
  currency: Currency;
  rates: DisplayRates;
}) {
  const amount = usdtNumber(transaction.amount);
  const tone = amount > 0 ? 'tx-positive' : amount < 0 ? 'tx-negative' : '';
  const isIncoming =
    transaction.kind === 'deposit' ||
    transaction.kind === 'gift_deposit' ||
    transaction.kind === 'arena_win' ||
    transaction.kind === 'case_win' ||
    transaction.kind === 'withdrawal_refund' ||
    (amount > 0 && transaction.kind !== 'arena_entry');
  const iconTone =
    transaction.kind === 'arena_entry' || transaction.kind === 'withdrawal_hold' || amount < 0
      ? 'row-icon-red'
      : isIncoming
        ? 'row-icon-green'
        : '';
  return (
    <li className="tx-row">
      <div className={`row-icon ${iconTone}`} aria-hidden="true">
        {transactionIcon(transaction.kind)}
      </div>
      <div className="tx-body">
        <b>{transaction.title}</b>
        <span>{formatDateTime(transaction.created_at)}</span>
      </div>
      <b className={`tx-amount ${tone}`}>{signedMoney(transaction.amount, currency, rates)}</b>
    </li>
  );
}

export function ProfileTab({
  me,
  config,
  currency,
  rates,
  refreshing,
  onChangeCurrency,
  onOpenWallet,
  onRefresh,
}: ProfileTabProps) {
  const [avatarFailed, setAvatarFailed] = useState(false);
  const user = me.user;
  const name = fullName(user.first_name, user.last_name);
  const initial = (name.trim().charAt(0) || '?').toUpperCase();
  const showPhoto = Boolean(user.photo_url) && !avatarFailed;

  useEffect(() => {
    setAvatarFailed(false);
  }, [user.photo_url]);
  const paymentsAvailable = config.payments_enabled && me.payments_enabled;
  const subtitle = user.username
    ? `@${user.username}`
    : user.telegram_linked
      ? 'Telegram-аккаунт'
      : 'Гостевой аккаунт';

  return (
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
            {showPhoto && user.photo_url ? (
              <img
                src={user.photo_url}
                alt=""
                referrerPolicy="no-referrer"
                onError={() => setAvatarFailed(true)}
              />
            ) : (
              <span>{initial}</span>
            )}
          </div>
          <div className="profile-meta">
            <h2>{name}</h2>
            <p>{subtitle}</p>
          </div>
        </div>
      </section>

      <section className="card balance-card" aria-label="Баланс">
        <span className="balance-label">Баланс</span>
        <div className="balance-value">{formatMoney(me.balance, currency, rates)}</div>
        <div className="balance-usdt">
          {currency === 'USDT'
            ? 'Все расчёты проходят в USDT'
            : `На счёте ${me.balance} USDT · все расчёты проходят в USDT`}
        </div>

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
                onClick={() => onChangeCurrency(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>
          <p className="hint">
            Ориентировочный курс: 1 USDT ≈ {formatRate(rates.RUB)} ₽ и {formatRate(rates.STARS)} ⭐.
            Переключение валюты не меняет баланс, ставки и выплаты — они остаются в USDT.
          </p>
        </div>
      </section>

      <div className="wallet-actions">
        <button type="button" className="btn btn-primary" onClick={onOpenWallet}>
          <ArrowDownToLine size={17} />
          Пополнить
        </button>
        <button type="button" className="btn btn-secondary" onClick={onOpenWallet}>
          <ArrowUpFromLine size={17} />
          Вывести
        </button>
      </div>

      {paymentsAvailable ? (
        <div className="pay-note">
          <ShieldCheck size={14} />
          <span>
            Пополнение — в USDT через Crypto Pay (комиссия сервиса {formatFeePercent(config.deposit_fee_percent)}%).
            {config.withdrawals_enabled
              ? config.auto_withdrawals_enabled
                ? ` Вывод USDT — от ${formatMoney(config.min_withdrawal, currency, rates)}: бот сразу создаёт чек Crypto Pay и присылает его в Telegram.`
                : ` Вывод USDT — от ${formatMoney(config.min_withdrawal, currency, rates)}: заявку завершает администратор.`
              : ' Вывод временно недоступен.'}
          </span>
        </div>
      ) : (
        <div className="pay-note pay-note-warn">
          <Lock size={14} />
          <span>
            Пополнение временно недоступно: платёжный модуль Crypto Pay не настроен на
            сервере.
          </span>
        </div>
      )}

      {!user.telegram_linked && (
        <div className="pay-note pay-note-muted">
          <Info size={14} />
          <span>
            Аккаунт привязан к этому браузеру. Чтобы не потерять баланс при смене устройства,
            нужен вход через Telegram-бота.
          </span>
        </div>
      )}

      <div className="section-title">
        <h3>История операций</h3>
        <button
          type="button"
          className="icon-btn icon-btn-ghost"
          onClick={onRefresh}
          aria-label="Обновить историю операций"
          disabled={refreshing}
        >
          <RefreshCw size={15} className={refreshing ? 'spin' : ''} />
        </button>
      </div>

      {me.transactions.length === 0 ? (
        <div className="empty-row">
          <div className="empty-row-icon" aria-hidden="true">
            <History size={17} />
          </div>
          <div>
            <b>Операций пока нет</b>
            <span>Здесь появятся пополнения, входы в арены и выигрыши.</span>
          </div>
        </div>
      ) : (
        <ul className="tx-list">
          {me.transactions.map((transaction) => (
            <TransactionRow
              key={transaction.id}
              transaction={transaction}
              currency={currency}
              rates={rates}
            />
          ))}
        </ul>
      )}
    </>
  );
}
