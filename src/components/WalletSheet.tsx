import { useState, type FormEvent } from 'react';
import {
  ArrowUpFromLine,
  Check,
  ExternalLink,
  Lock,
  ShieldCheck,
} from 'lucide-react';
import { errorMessage } from '../api';
import {
  centsToInput,
  centsToUsdt,
  formatMoney,
  parseCents,
  toCents,
} from '../format';
import { initTelegram } from '../telegram';
import type { AppConfig, Currency, DisplayRates, Invoice, MeResponse } from '../types';
import { Sheet } from './Sheet';

type WalletSheetProps = {
  config: AppConfig;
  me: MeResponse;
  currency: Currency;
  rates: DisplayRates;
  invoice: Invoice | null;
  onInvoiceChange: (invoice: Invoice | null) => void;
  onClose: () => void;
  onDeposit: (amount: string) => Promise<void>;
    onCheck: (invoiceId: string) => Promise<void>;
  onWithdrawal: (amount: string, contact: string) => Promise<void>;
};

const DEPOSIT_PRESETS_CENTS = [5_00, 10_00, 25_00, 50_00, 100_00];

function invoicePayUrl(invoice: Invoice, insideTelegram: boolean): string | null {
  if (insideTelegram) {
    return invoice.mini_app_invoice_url || invoice.bot_invoice_url || invoice.pay_url;
  }
  return invoice.pay_url || invoice.bot_invoice_url;
}

export function WalletSheet({
  config,
  me,
  currency,
  rates,
  invoice,
  onInvoiceChange,
  onClose,
  onDeposit,
  onCheck,
  onWithdrawal,
}: WalletSheetProps) {
  const [withdrawAmount, setWithdrawAmount] = useState('5');
  const [telegramContact, setTelegramContact] = useState('');
  const [withdrawMessage, setWithdrawMessage] = useState('');
  const [withdrawSubmitted, setWithdrawSubmitted] = useState(false);
  const [withdrawBusy, setWithdrawBusy] = useState(false);
  const tg = initTelegram();
  const [amountInput, setAmountInput] = useState('10');
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [checkError, setCheckError] = useState<string | null>(null);

  const minCents = toCents(config.min_deposit);
  const maxCents = toCents(config.max_deposit);
  const amountCents = parseCents(amountInput);

  const presets = DEPOSIT_PRESETS_CENTS.filter((cents) => cents >= minCents && cents <= maxCents);
  if (presets.length === 0) presets.push(minCents);

  let amountError: string | null = null;
  if (amountInput.trim() !== '' && amountCents === null) {
    amountError = 'Введите сумму, например 10 или 25.50.';
  } else if (amountCents !== null && amountCents < minCents) {
    amountError = `Минимальная сумма пополнения — ${config.min_deposit} USDT.`;
  } else if (amountCents !== null && amountCents > maxCents) {
    amountError = `Максимальная сумма пополнения — ${config.max_deposit} USDT.`;
  }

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

  const payUrl = invoice && invoice.status === 'active' ? invoicePayUrl(invoice, tg.insideTelegram) : null;
  const balanceSub =
    currency === 'USDT'
      ? 'Все операции проходят в USDT'
      : `${me.balance} USDT на счёте · операции проходят в USDT`;

  return (
    <Sheet title="Кошелёк" onClose={onClose}>
      <div className="sheet-balance">
        <span>Баланс</span>
        <b>{formatMoney(me.balance, currency, rates)}</b>
        <small>{balanceSub}</small>
      </div>

      <section className="withdraw-section">
        <h3>Вывод USDT · от 5 USDT</h3>
        <p className="hint">Заявка отправится администратору для ручной выплаты. Укажите Telegram для связи; баланс резервируется при подаче заявки.</p>
        <form onSubmit={async (event) => {
          event.preventDefault();
          if (withdrawBusy) return;
          if (!/^@[A-Za-z0-9_]{5,32}$/.test(telegramContact)) { setWithdrawMessage('Укажите Telegram username в формате @username.'); return; }
          if (toCents(withdrawAmount) < 500) { setWithdrawMessage('Минимальная сумма вывода — 5.00 USDT.'); return; }
          setWithdrawBusy(true); setWithdrawMessage('');
          try {
            await onWithdrawal(withdrawAmount, telegramContact);
            setWithdrawSubmitted(true);
            setWithdrawMessage('Заявка отправлена. Администратор свяжется с вами в Telegram.');
          } catch (error) { setWithdrawMessage(errorMessage(error)); }
          finally { setWithdrawBusy(false); }
        }}>
          <label className="field"><span className="field-label">Сумма</span><div className="amount-input"><input value={withdrawAmount} onChange={(e) => setWithdrawAmount(e.target.value)} inputMode="decimal" /><span>USDT</span></div></label>
          <label className="field"><span className="field-label">Ваш Telegram username</span><div className="amount-input"><input value={telegramContact} onChange={(e) => setTelegramContact(e.target.value)} placeholder="@username" autoComplete="off" /></div></label>
          {withdrawMessage && <p className="hint" role="status">{withdrawMessage}</p>}
          <button className="btn btn-secondary btn-block" type="submit" disabled={withdrawBusy || withdrawSubmitted}>{withdrawBusy ? 'Отправляем…' : withdrawSubmitted ? 'Заявка отправлена' : 'Подать заявку на вывод'}</button>
        </form>
      </section>

      {invoice && invoice.credited ? (
        <div className="deposit-result deposit-success">
          <div className="success-icon" aria-hidden="true">
            <Check size={24} strokeWidth={2.5} />
          </div>
          <h3>Баланс пополнен</h3>
          <p>
            Зачислено <b>+{invoice.amount} USDT</b>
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
              <b>{invoice.amount} USDT</b>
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
            автоматически, как только платёж подтвердится.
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

          <p className="hint">
            Минимум {config.min_deposit} USDT, максимум {config.max_deposit} USDT. Оплата
            принимается в USDT через Crypto Pay, баланс пополняется в USDT.
          </p>

          <button
            type="submit"
            className="btn btn-primary btn-block"
            disabled={busy || amountCents === null || amountError !== null}
          >
            {busy
              ? 'Создаём счёт…'
              : `Пополнить · ${amountCents !== null ? centsToUsdt(amountCents) : '0.00'} USDT`}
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

      <div className="withdraw-block">
        <div className="sheet-row">
          <div className="row-icon row-icon-muted" aria-hidden="true">
            <ArrowUpFromLine size={17} />
          </div>
          <div>
            <b>Вывод средств</b>
            <span>Crypto Pay • USDT</span>
          </div>
          <span className="status-badge">Скоро</span>
        </div>
        <p className="hint">
          Вывод пока не подключён: заявки не создаются и средства не списываются.
        </p>
      </div>

      <div className="sheet-trust">
        <ShieldCheck size={14} />
        <span>Платёж подтверждается Crypto Pay, баланс хранится на сервере в USDT.</span>
      </div>
    </Sheet>
  );
}
