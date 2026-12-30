import { useState, type FormEvent } from 'react';
import {
  ArrowUpFromLine,
  Check,
  ExternalLink,
  Lock,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { errorMessage } from '../api';
import {
  centsToInput,
  centsToUsdt,
  formatDateTime,
  formatMoney,
  parseCents,
  toCents,
} from '../format';
import { initTelegram } from '../telegram';
import type {
  AppConfig,
  Currency,
  DisplayRates,
  Invoice,
  MeResponse,
  Withdrawal,
  WithdrawalResponse,
} from '../types';
import { GiftDeposit } from './GiftDeposit';
import { Sheet } from './Sheet';

type ToastKind = 'info' | 'success' | 'error';

type WalletSheetProps = {
  config: AppConfig;
  me: MeResponse;
  token: string;
  currency: Currency;
  rates: DisplayRates;
  invoice: Invoice | null;
  onInvoiceChange: (invoice: Invoice | null) => void;
  onClose: () => void;
  onDeposit: (amount: string) => Promise<void>;
  onCheck: (invoiceId: string) => Promise<void>;
  onWithdrawal: (amount: string, contact: string) => Promise<WithdrawalResponse>;
  onBalance: (balance: string) => void;
  onRefreshMe: () => void;
  onToast: (text: string, kind?: ToastKind) => void;
  onApiFailure: (error: unknown) => void;
};

const DEPOSIT_PRESETS_CENTS = [5_00, 10_00, 25_00, 50_00, 100_00];
const CONTACT_PATTERN = /^@[A-Za-z0-9_]{5,32}$/;

function invoicePayUrl(invoice: Invoice, insideTelegram: boolean): string | null {
  if (insideTelegram) {
    return invoice.mini_app_invoice_url || invoice.bot_invoice_url || invoice.pay_url;
  }
  return invoice.pay_url || invoice.bot_invoice_url;
}

function formatPercent(value: number): string {
  return new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(value);
}

function withdrawalStatusLabel(status: string): string {
  if (status === 'paid') return 'Выплачено';
  if (status === 'cancelled') return 'Отменено · сумма возвращена на баланс';
  return 'В обработке';
}

function WithdrawalRow({
  item,
  money,
  onOpenLink,
}: {
  item: Withdrawal;
  money: (value: string | number) => string;
  onOpenLink: (url: string) => void;
}) {
  const methodNote =
    item.method === 'check' ? ' · чек Crypto Pay' : item.method === 'manual' ? ' · выплата вручную' : '';
  const statusClass =
    item.status === 'paid' ? 'is-paid' : item.status === 'cancelled' ? 'is-cancelled' : 'is-pending';
  return (
    <li className={`withdraw-item ${statusClass}`}>
      <div className="withdraw-item-body">
        <b>
          {money(item.amount)} <span>· {item.contact}</span>
        </b>
        <small>
          {withdrawalStatusLabel(item.status)}
          {methodNote}
          {item.created_at ? ` · ${formatDateTime(item.created_at)}` : ''}
        </small>
        {item.status === 'pending' && item.payout_error && (
          <em className="withdraw-item-error">{item.payout_error}</em>
        )}
      </div>
      {item.status === 'paid' && item.check_url && (
        <button
          type="button"
          className="link-btn withdraw-item-link"
          onClick={() => item.check_url && onOpenLink(item.check_url)}
        >
          Получить USDT
        </button>
      )}
    </li>
  );
}

export function WalletSheet({
  config,
  me,
  token,
  currency,
  rates,
  invoice,
  onInvoiceChange,
  onClose,
  onDeposit,
  onCheck,
  onWithdrawal,
  onBalance,
  onRefreshMe,
  onToast,
  onApiFailure,
}: WalletSheetProps) {
  const tg = initTelegram();
  const money = (value: string | number) => formatMoney(value, currency, rates);
  const feePercent = config.deposit_fee_percent;

  const [amountInput, setAmountInput] = useState('10');
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [checkError, setCheckError] = useState<string | null>(null);

  const [withdrawAmount, setWithdrawAmount] = useState(() => config.min_withdrawal);
  const [telegramContact, setTelegramContact] = useState(() =>
    me.user.telegram_linked && me.user.username ? `@${me.user.username}` : '',
  );
  const [withdrawBusy, setWithdrawBusy] = useState(false);
  const [withdrawError, setWithdrawError] = useState<string | null>(null);
  const [withdrawResult, setWithdrawResult] = useState<WithdrawalResponse | null>(null);

  const minCents = toCents(config.min_deposit);
  const maxCents = toCents(config.max_deposit);
  const amountCents = parseCents(amountInput);
  const feeCents = amountCents !== null ? Math.round((amountCents * feePercent) / 100) : 0;
  const payCents = amountCents !== null ? amountCents + feeCents : 0;

  const presets = DEPOSIT_PRESETS_CENTS.filter((cents) => cents >= minCents && cents <= maxCents);
  if (presets.length === 0) presets.push(minCents);

  let amountError: string | null = null;
  if (amountInput.trim() !== '' && amountCents === null) {
    amountError = 'Введите сумму, например 10 или 25.50.';
  } else if (amountCents !== null && amountCents < minCents) {
    amountError = `Минимальная сумма пополнения — ${money(config.min_deposit)}.`;
  } else if (amountCents !== null && amountCents > maxCents) {
    amountError = `Максимальная сумма пополнения — ${money(config.max_deposit)}.`;
  }

  const minWithdrawCents = toCents(config.min_withdrawal);
  const balanceCents = toCents(me.balance);
  const withdrawCents = parseCents(withdrawAmount);

  const submitDeposit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || amountCents === null || amountError !== null) return;
    setBusy(true);
    setFormError(null);
    setCheckError(null);
    try {
      await onDeposit(centsToUsdt(amountCents));
    } catch (error) {
      setFormError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  };

  const checkNow = async (invoiceId: string) => {
    if (checking) return;
    setChecking(true);
    setCheckError(null);
    try {
      await onCheck(invoiceId);
    } catch (error) {
      setCheckError(errorMessage(error));
    } finally {
      setChecking(false);
    }
  };

  const submitWithdrawal = async (event: FormEvent) => {
    event.preventDefault();
    if (withdrawBusy) return;
    const contact = telegramContact.trim();
    setWithdrawError(null);
    if (!CONTACT_PATTERN.test(contact)) {
      setWithdrawError('Укажите Telegram username в формате @username (5–32 латинских букв, цифр или _).');
      return;
    }
    if (withdrawCents === null) {
      setWithdrawError('Введите сумму вывода, например 5 или 10.50.');
      return;
    }
    if (withdrawCents < minWithdrawCents) {
      setWithdrawError(`Минимальная сумма вывода — ${money(config.min_withdrawal)}.`);
      return;
    }
    if (withdrawCents > balanceCents) {
      setWithdrawError(`Недостаточно средств: на балансе ${money(me.balance)}.`);
      return;
    }
    setWithdrawBusy(true);
    try {
      const result = await onWithdrawal(centsToUsdt(withdrawCents), contact);
      setWithdrawResult(result);
    } catch (error) {
      setWithdrawResult(null);
      setWithdrawError(errorMessage(error));
    } finally {
      setWithdrawBusy(false);
    }
  };

  const payUrl = invoice && invoice.status === 'active' ? invoicePayUrl(invoice, tg.insideTelegram) : null;
  const balanceSub =
    currency === 'USDT'
      ? 'Все операции проходят в USDT'
      : `${me.balance} USDT на счёте · операции проходят в USDT`;
  const autoWithdraw = config.withdrawals_enabled && config.auto_withdrawals_enabled;

  return (
    <Sheet title="Кошелёк" onClose={onClose}>
      <div className="sheet-balance">
        <span>Баланс</span>
        <b>{money(me.balance)}</b>
        <small>{balanceSub}</small>
      </div>

      {invoice && invoice.credited ? (
        <div className="deposit-result deposit-success">
          <div className="success-icon" aria-hidden="true">
            <Check size={24} strokeWidth={2.5} />
          </div>
          <h3>Баланс пополнен</h3>
          <p>
            Зачислено <b>+{money(invoice.amount)}</b>
          </p>
          <button type="button" className="btn btn-primary btn-block" onClick={onClose}>
            Готово
          </button>
        </div>
      ) : invoice && invoice.status === 'active' ? (
        <div className="deposit-result deposit-pending">
          <div className="invoice-box">
            <div>
              <span>Счёт на пополнение</span>
              <b>{money(invoice.pay_amount)}</b>
              <small className="invoice-breakdown">
                Пополнение {money(invoice.amount)}
                {Number(invoice.fee) > 0 ? ` + комиссия ${money(invoice.fee)}` : ''}
              </small>
            </div>
            <span className="status-badge status-badge-wait">
              <span className="pulse-dot" aria-hidden="true" />
              Ожидаем оплату
            </span>
          </div>

          <button
            type="button"
            className="btn btn-primary btn-block"
            onClick={() => payUrl && tg.openExternal(payUrl)}
            disabled={!payUrl}
          >
            <ExternalLink size={16} />
            Оплатить в Crypto Pay
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-block"
            onClick={() => void checkNow(invoice.id)}
            disabled={checking}
          >
            {checking ? 'Проверяем…' : 'Я оплатил — проверить'}
          </button>

          {checkError && (
            <p className="form-error" role="alert">
              {checkError}
            </p>
          )}

          <p className="hint center">
            Счёт откроется в Crypto Pay. После оплаты вернитесь сюда — баланс пополнится
            автоматически, как только платёж подтвердится. На баланс зачисляется сумма
            пополнения {money(invoice.amount)}.
          </p>
          <button
            type="button"
            className="link-btn"
            onClick={() => {
              setCheckError(null);
              onInvoiceChange(null);
            }}
          >
            Изменить сумму
          </button>
        </div>
      ) : invoice ? (
        <div className="deposit-result">
          <p className="form-error center" role="alert">
            {invoice.status === 'expired'
              ? 'Срок действия счёта истёк. Создайте новый счёт.'
              : invoice.status === 'cancelled'
                ? 'Счёт отменён. Создайте новый счёт.'
                : 'Не удалось создать счёт. Попробуйте ещё раз.'}
          </p>
          <button
            type="button"
            className="btn btn-primary btn-block"
            onClick={() => onInvoiceChange(null)}
          >
            Создать новый счёт
          </button>
        </div>
      ) : config.payments_enabled && me.payments_enabled ? (
        <form className="sheet-form" onSubmit={submitDeposit} noValidate>
          <label className="field">
            <span className="field-label">Сумма пополнения</span>
            <div className="amount-input">
              <input
                type="text"
                inputMode="decimal"
                autoComplete="off"
                placeholder={config.min_deposit}
                value={amountInput}
                aria-invalid={(formError ?? amountError) !== null}
                onChange={(event) => {
                  setAmountInput(event.target.value);
                  setFormError(null);
                }}
              />
              <span>USDT</span>
            </div>
          </label>

          <div className="chips" role="group" aria-label="Быстрый выбор суммы">
            {presets.map((cents) => (
              <button
                key={cents}
                type="button"
                className={`chip ${amountCents === cents ? 'active' : ''}`}
                onClick={() => {
                  setAmountInput(centsToInput(cents));
                  setFormError(null);
                }}
              >
                {centsToInput(cents)}
              </button>
            ))}
          </div>

          {(formError ?? amountError) && (
            <p className="form-error" role="alert">
              {formError ?? amountError}
            </p>
          )}

          {amountCents !== null && amountError === null && (
            <div className="fee-breakdown" aria-live="polite">
              <div>
                <span>Пополнение на баланс</span>
                <b>{money(centsToUsdt(amountCents))}</b>
              </div>
              {feeCents > 0 && (
                <div>
                  <span>Комиссия сервиса · {formatPercent(feePercent)}%</span>
                  <b>{money(centsToUsdt(feeCents))}</b>
                </div>
              )}
              <div className="fee-total">
                <span>К оплате в Crypto Pay</span>
                <b>{money(centsToUsdt(payCents))}</b>
              </div>
            </div>
          )}

          <p className="hint">
            Минимум {money(config.min_deposit)}, максимум {money(config.max_deposit)}. Оплата
            принимается в USDT через Crypto Pay; комиссия сервиса {formatPercent(feePercent)}%
            добавляется к счёту, на баланс зачисляется введённая сумма.
          </p>

          <button
            type="submit"
            className="btn btn-primary btn-block"
            disabled={busy || amountCents === null || amountError !== null}
          >
            {busy
              ? 'Создаём счёт…'
              : `Пополнить · ${amountCents !== null ? money(centsToUsdt(amountCents)) : money(0)}`}
          </button>
        </form>
      ) : (
        <div className="sheet-note">
          <Lock size={14} />
          <p>
            Пополнение временно недоступно: платёжный модуль Crypto Pay не настроен на
            сервере.
          </p>
        </div>
      )}

      <GiftDeposit
        token={token}
        currency={currency}
        rates={rates}
        onBalance={onBalance}
        onRefreshMe={onRefreshMe}
        onToast={onToast}
        onApiFailure={onApiFailure}
      />

      {config.withdrawals_enabled && (
        <section className="withdraw-section" aria-label="Вывод USDT">
          <h3>Вывод USDT · от {money(config.min_withdrawal)}</h3>
          <p className="hint">
            {autoWithdraw
              ? 'Бот сразу создаст чек Crypto Pay на указанный @username и пришлёт его вам в Telegram. Баланс резервируется при подаче заявки; если автовыплата не сработает, заявку завершит администратор.'
              : 'Заявка резервирует баланс; администратор завершит выплату вручную или отменит её с возвратом.'}
          </p>
          <form className="withdraw-form" onSubmit={submitWithdrawal} noValidate>
            <label className="field">
              <span className="field-label">Сумма вывода</span>
              <div className="amount-input">
                <input
                  type="text"
                  inputMode="decimal"
                  autoComplete="off"
                  value={withdrawAmount}
                  aria-invalid={withdrawError !== null}
                  onChange={(event) => {
                    setWithdrawAmount(event.target.value);
                    setWithdrawError(null);
                    setWithdrawResult(null);
                  }}
                />
                <span>USDT</span>
              </div>
            </label>
            <label className="field">
              <span className="field-label">Ваш Telegram username</span>
              <div className="amount-input">
                <input
                  type="text"
                  value={telegramContact}
                  onChange={(event) => {
                    setTelegramContact(event.target.value);
                    setWithdrawError(null);
                    setWithdrawResult(null);
                  }}
                  placeholder="@username"
                  autoComplete="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
              </div>
            </label>
            {withdrawCents !== null && withdrawCents >= minWithdrawCents && currency !== 'USDT' && (
              <p className="hint">
                К выводу: {money(centsToUsdt(withdrawCents))} · сумма вводится и выплачивается в USDT
              </p>
            )}
            {withdrawError && (
              <p className="form-error" role="alert">
                {withdrawError}
              </p>
            )}
            {withdrawResult && (
              <div
                className={`withdraw-result ${withdrawResult.status === 'paid' ? 'is-success' : 'is-pending'}`}
                role="status"
              >
                {withdrawResult.status === 'paid' && withdrawResult.check_url ? (
                  <>
                    <b>
                      <Sparkles size={15} aria-hidden="true" /> Чек на {money(withdrawResult.amount)} создан
                    </b>
                    <span>
                      {withdrawResult.duplicate
                        ? 'Заявка уже создавалась ранее. Если сообщение с чеком не пришло — откройте чек по кнопке ниже.'
                        : withdrawResult.notified
                          ? `Бот отправил чек вам в Telegram — нажмите там «Получить USDT». Получатель: ${withdrawResult.contact}.`
                          : `Сообщение в Telegram доставить не удалось — откройте чек по кнопке ниже. Получатель: ${withdrawResult.contact}.`}
                    </span>
                    <button
                      type="button"
                      className="btn btn-primary btn-block"
                      onClick={() => withdrawResult.check_url && tg.openExternal(withdrawResult.check_url)}
                    >
                      <ExternalLink size={16} />
                      Открыть чек Crypto Pay
                    </button>
                  </>
                ) : (
                  <>
                    <b>Заявка на {money(withdrawResult.amount)} создана</b>
                    <span>
                      {withdrawResult.payout_error
                        ? `Автовыплата не сработала: ${withdrawResult.payout_error} `
                        : 'Чек пока не создан. '}
                      Сумма зарезервирована — администратор завершит выплату или отменит заявку с
                      возвратом на баланс.
                    </span>
                  </>
                )}
              </div>
            )}
            <button
              className="btn btn-primary btn-block"
              type="submit"
              disabled={withdrawBusy}
            >
              <ArrowUpFromLine size={16} />
              {withdrawBusy
                ? 'Создаём чек…'
                : withdrawCents !== null && withdrawCents >= minWithdrawCents && withdrawCents <= balanceCents
                  ? `Вывести · ${money(centsToUsdt(withdrawCents))}`
                  : 'Вывести USDT'}
            </button>
          </form>

          {me.withdrawals.length > 0 && (
            <div className="withdraw-history">
              <span className="withdraw-history-title">Последние выводы</span>
              <ul>
                {me.withdrawals.map((item) => (
                  <WithdrawalRow
                    key={item.id}
                    item={item}
                    money={money}
                    onOpenLink={tg.openExternal}
                  />
                ))}
              </ul>
            </div>
          )}
        </section>
      )}
      {!config.withdrawals_enabled && (
        <div className="sheet-note">
          <Lock size={14} />
          <p>Вывод USDT временно недоступен.</p>
        </div>
      )}

      <div className="sheet-trust">
        <ShieldCheck size={14} />
        <span>
          Платёж подтверждается Crypto Pay, баланс хранится на сервере в USDT. Вывод от{' '}
          {money(config.min_withdrawal)}.
        </span>
      </div>
    </Sheet>
  );
}
