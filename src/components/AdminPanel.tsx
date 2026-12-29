import { useState, type FormEvent } from 'react';
import { api, ApiError, errorMessage } from '../api';

type Pending = { telegramId: string; amount: string; requestId: string };
const KEY = 'arena:pending-admin-credit';

function loadPending(): Pending | null {
  try { return JSON.parse(localStorage.getItem(KEY) ?? 'null') as Pending | null; } catch { return null; }
}

export function AdminPanel({ token, onRefresh }: { token: string; onRefresh: () => void }) {
  const [telegramId, setTelegramId] = useState('8207440476');
  const [amount, setAmount] = useState('');
  const [pending, setPending] = useState<Pending | null>(loadPending);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');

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
      setMessage(`Начислено. Баланс пользователя: ${result.balance} USDT${result.duplicate ? ' (операция уже была выполнена)' : ''}.`);
      onRefresh();
    } catch (error) {
      if (error instanceof ApiError && [400, 403, 404, 422].includes(error.status)) {
        localStorage.removeItem(KEY);
        setPending(null);
        setMessage(errorMessage(error));
      } else {
        setMessage(`${errorMessage(error)} Повторите запрос: повтор не создаст второе начисление.`);
      }
    } finally { setBusy(false); }
  };

  return (
    <section className="card" style={{ margin: '16px 0' }} aria-label="Админ-панель">
      <h3>Админ-панель · начисление USDT</h3>
      <p className="hint">Начисление меняет внутренний баланс, но не пополняет кошелёк Crypto Pay. Получатель должен войти в приложение через Telegram.</p>
      <form onSubmit={submit}>
        <label htmlFor="admin-id">Telegram ID получателя</label>
        <div className="amount-input"><input id="admin-id" value={pending?.telegramId ?? telegramId} disabled={busy || !!pending} onChange={(e) => setTelegramId(e.target.value)} inputMode="numeric" /></div>
        <label htmlFor="admin-amount">Сумма USDT</label>
        <div className="amount-input"><input id="admin-amount" value={pending?.amount ?? amount} disabled={busy || !!pending} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" /><span>USDT</span></div>
        <button className="btn btn-primary btn-block" type="submit" disabled={busy} style={{ marginTop: 12 }}>{busy ? 'Выполняется…' : pending ? 'Повторить запрос' : 'Начислить баланс'}</button>
      </form>
      {message && <p className="hint" role="status">{message}</p>}
    </section>
  );
}
