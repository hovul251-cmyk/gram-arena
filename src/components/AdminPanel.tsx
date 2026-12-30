import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ExternalLink, RefreshCw, RotateCcw } from 'lucide-react';
import { api, ApiError, errorMessage } from '../api';
import { formatDateTime } from '../format';
import { initTelegram } from '../telegram';
import type { AdminWithdrawal } from '../types';

type Pending = { telegramId: string; amount: string; requestId: string };
const KEY = 'arena:pending-admin-credit';

function loadPending(): Pending | null {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? 'null') as Pending | null;
  } catch {
    return null;
  }
}

function statusLabel(status: string): string {
  if (status === 'paid') return 'Выплачено';
  if (status === 'cancelled') return 'Отменено · возврат';
  return 'Ожидает';
}

function methodLabel(method: string | null): string {
  if (method === 'check') return 'чек Crypto Pay';
  if (method === 'manual') return 'вручную';
  return '';
}

export function AdminPanel({ token, onRefresh }: { token: string; onRefresh: () => void }) {
  const tg = initTelegram();
  const [telegramId, setTelegramId] = useState('8207440476');
  const [amount, setAmount] = useState('');
  const [pending, setPending] = useState<Pending | null>(loadPending);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [withdrawals, setWithdrawals] = useState<AdminWithdrawal[]>([]);
  const [feesCollected, setFeesCollected] = useState('0.00');
  const [withdrawError, setWithdrawError] = useState('');
  const [loadingWithdrawals, setLoadingWithdrawals] = useState(false);
  const [actionBusyId, setActionBusyId] = useState<string | null>(null);

  const refreshWithdrawals = useCallback(async () => {
    setLoadingWithdrawals(true);
    try {
      const data = await api.adminWithdrawals(token);
      setWithdrawals(data.withdrawals);
      setFeesCollected(data.fees_collected);
      setWithdrawError('');
    } catch (error) {
      setWithdrawError(errorMessage(error));
    } finally {
      setLoadingWithdrawals(false);
    }
  }, [token]);

  useEffect(() => {
    void refreshWithdrawals();
  }, [refreshWithdrawals]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    if (!pending && (!/^\d+$/.test(telegramId) || !/^\d+(\.\d{1,2})?$/.test(amount) || Number(amount) <= 0)) {
      setMessage('Укажите Telegram ID и сумму в USDT (до двух знаков после точки).');
      return;
    }
    const operation = pending ?? { telegramId, amount, requestId: crypto.randomUUID() };
    if (!window.confirm(`Начислить ${operation.amount} USDT пользователю Telegram ${operation.telegramId}?`)) return;
    setBusy(true);
    setMessage('');
    try {
      localStorage.setItem(KEY, JSON.stringify(operation));
      setPending(operation);
      const result = await api.adminCredit(token, operation.telegramId, operation.amount, operation.requestId);
      localStorage.removeItem(KEY);
      setPending(null);
      setAmount('');
      setMessage(`Начислено. Баланс пользователя: ${result.balance} USDT${result.duplicate ? ' (операция уже выполнена)' : ''}.`);
      onRefresh();
    } catch (error) {
      if (error instanceof ApiError && [400, 403, 404, 422].includes(error.status)) {
        localStorage.removeItem(KEY);
        setPending(null);
      }
      setMessage(errorMessage(error));
    } finally {
      setBusy(false);
    }
  };

  const resolve = async (id: string, action: 'paid' | 'cancel' | 'retry') => {
    const question =
      action === 'paid'
        ? 'Подтвердить, что перевод уже отправлен вручную?'
        : action === 'cancel'
          ? 'Отменить заявку и вернуть сумму на баланс?'
          : 'Создать чек Crypto Pay ещё раз? Убедитесь, что прошлая попытка не создала чек (особенно после таймаута).';
    if (!window.confirm(question)) return;
    setActionBusyId(id);
    setWithdrawError('');
    try {
      await api.resolveWithdrawal(token, id, action);
      await refreshWithdrawals();
      onRefresh();
    } catch (error) {
      setWithdrawError(errorMessage(error));
    } finally {
      setActionBusyId(null);
    }
  };

  const pendingCount = withdrawals.filter((item) => item.status === 'pending').length;

  return (
    <>
      <section className="card admin-panel" aria-label="Админ-панель">
        <h3>Админ-панель · начисление USDT</h3>
        <p className="hint">Начисление меняет внутренний баланс, не пополняя Crypto Pay.</p>
        <form onSubmit={submit}>
          <label htmlFor="admin-id">Telegram ID получателя</label>
          <div className="amount-input">
            <input
              id="admin-id"
              value={pending?.telegramId ?? telegramId}
              disabled={busy || !!pending}
              onChange={(e) => setTelegramId(e.target.value)}
              inputMode="numeric"
            />
          </div>
          <label htmlFor="admin-amount">Сумма USDT</label>
          <div className="amount-input">
            <input
              id="admin-amount"
              value={pending?.amount ?? amount}
              disabled={busy || !!pending}
              onChange={(e) => setAmount(e.target.value)}
              inputMode="decimal"
            />
            <span>USDT</span>
          </div>
          <button className="btn btn-primary btn-block admin-submit" type="submit" disabled={busy}>
            {busy ? 'Выполняется…' : pending ? 'Повторить запрос' : 'Начислить баланс'}
          </button>
        </form>
        {message && <p className="hint" role="status">{message}</p>}
      </section>

      <section className="card admin-panel" aria-label="Заявки на вывод">
        <div className="admin-withdraw-head">
          <div>
            <h3>Заявки на вывод</h3>
            <p className="hint admin-withdraw-stats">
              Ожидают: {pendingCount} · Комиссия с пополнений: <b>{feesCollected} USDT</b>
            </p>
          </div>
          <button
            type="button"
            className="btn btn-secondary admin-refresh"
            onClick={() => void refreshWithdrawals()}
            disabled={loadingWithdrawals}
          >
            <RefreshCw size={14} className={loadingWithdrawals ? 'spin' : ''} />
            Обновить
          </button>
        </div>
        {withdrawError && <p className="form-error" role="alert">{withdrawError}</p>}
        {withdrawals.length === 0 ? (
          <p className="hint">Заявок на вывод пока нет.</p>
        ) : (
          <div className="admin-withdraw-list">
            {withdrawals.map((w) => (
              <div className={`admin-withdraw-row is-${w.status}`} key={w.id}>
                <div className="admin-withdraw-top">
                  <b>{w.amount} USDT · {w.contact}</b>
                  <span className={`admin-status admin-status-${w.status}`}>{statusLabel(w.status)}</span>
                </div>
                <span className="admin-withdraw-meta">
                  Telegram ID: {w.telegram_id ?? 'не привязан'}
                  {w.username ? ` (@${w.username})` : ''}
                  {w.method ? ` · ${methodLabel(w.method)}` : ''}
                  {w.created_at ? ` · ${formatDateTime(w.created_at)}` : ''}
                </span>
                {w.payout_error && w.status === 'pending' && (
                  <em className="admin-withdraw-error">{w.payout_error}</em>
                )}
                {w.check_url && (
                  <button
                    type="button"
                    className="link-btn admin-check-link"
                    onClick={() => w.check_url && tg.openExternal(w.check_url)}
                  >
                    <ExternalLink size={13} />
                    Открыть чек получателя
                  </button>
                )}
                {w.status === 'pending' && (
                  <div className="admin-withdraw-actions">
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={actionBusyId === w.id}
                      onClick={() => void resolve(w.id, 'retry')}
                    >
                      <RotateCcw size={14} />
                      Повторить автовыплату
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      disabled={actionBusyId === w.id}
                      onClick={() => void resolve(w.id, 'paid')}
                    >
                      Отмечено выплаченным
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      disabled={actionBusyId === w.id}
                      onClick={() => void resolve(w.id, 'cancel')}
                    >
                      Отменить и вернуть
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </>
  );
}
