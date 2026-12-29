import { useEffect, useState, type FormEvent } from 'react';
import { api, ApiError, errorMessage } from '../api';

type Pending = { telegramId: string; amount: string; requestId: string };
type Withdrawal = { id: string; amount: string; contact: string; status: string; telegram_id: number | null; created_at: string };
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
  const [withdrawals, setWithdrawals] = useState<Withdrawal[]>([]);
  const [withdrawError, setWithdrawError] = useState('');
  const refreshWithdrawals = async () => {
    try { setWithdrawals((await api.adminWithdrawals(token)).withdrawals); setWithdrawError(''); }
    catch (error) { setWithdrawError(errorMessage(error)); }
  };
  useEffect(() => { void refreshWithdrawals(); }, [token]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    if (!pending && (!/^\d+$/.test(telegramId) || !/^\d+(\.\d{1,2})?$/.test(amount) || Number(amount) <= 0)) {
      setMessage('Укажите Telegram ID и сумму в USDT (до двух знаков после точки).'); return;
    }
    const operation = pending ?? { telegramId, amount, requestId: crypto.randomUUID() };
    if (!window.confirm(`Начислить ${operation.amount} USDT пользователю Telegram ${operation.telegramId}?`)) return;
    setBusy(true); setMessage('');
    try {
      localStorage.setItem(KEY, JSON.stringify(operation)); setPending(operation);
      const result = await api.adminCredit(token, operation.telegramId, operation.amount, operation.requestId);
      localStorage.removeItem(KEY); setPending(null); setAmount('');
      setMessage(`Начислено. Баланс пользователя: ${result.balance} USDT${result.duplicate ? ' (операция уже выполнена)' : ''}.`); onRefresh();
    } catch (error) {
      if (error instanceof ApiError && [400,403,404,422].includes(error.status)) { localStorage.removeItem(KEY); setPending(null); }
      setMessage(errorMessage(error));
    } finally { setBusy(false); }
  };
  const resolve = async (id: string, action: 'paid'|'cancel') => {
    if (!window.confirm(action === 'paid' ? 'Подтвердить, что перевод уже отправлен?' : 'Отменить заявку и вернуть сумму на баланс?')) return;
    try { await api.resolveWithdrawal(token,id,action); await refreshWithdrawals(); onRefresh(); }
    catch (error) { setWithdrawError(errorMessage(error)); }
  };

  return <>
    <section className="card admin-panel" aria-label="Админ-панель">
      <h3>Админ-панель · начисление USDT</h3>
      <p className="hint">Начисление меняет внутренний баланс, не пополняя Crypto Pay.</p>
      <form onSubmit={submit}>
        <label htmlFor="admin-id">Telegram ID получателя</label><div className="amount-input"><input id="admin-id" value={pending?.telegramId ?? telegramId} disabled={busy || !!pending} onChange={(e)=>setTelegramId(e.target.value)} inputMode="numeric" /></div>
        <label htmlFor="admin-amount">Сумма USDT</label><div className="amount-input"><input id="admin-amount" value={pending?.amount ?? amount} disabled={busy || !!pending} onChange={(e)=>setAmount(e.target.value)} inputMode="decimal" /><span>USDT</span></div>
        <button className="btn btn-primary btn-block" type="submit" disabled={busy} style={{marginTop:12}}>{busy?'Выполняется…':pending?'Повторить запрос':'Начислить баланс'}</button>
      </form>
      {message && <p className="hint" role="status">{message}</p>}
    </section>
    <section className="card admin-panel" aria-label="Заявки на вывод">
      <div className="admin-withdraw-head"><h3>Заявки на вывод</h3><button type="button" className="btn btn-secondary" onClick={()=>void refreshWithdrawals()}>Обновить</button></div>
      {withdrawError && <p className="form-error">{withdrawError}</p>}
      {withdrawals.length===0 ? <p className="hint">Ожидающих заявок нет.</p> : withdrawals.map((w)=><div className="admin-withdraw-row" key={w.id}>
        <b>{w.amount} USDT · {w.contact}</b><span>Telegram ID: {w.telegram_id ?? 'не привязан'} · {w.status}</span>
        {w.status==='pending' && <div className="admin-withdraw-actions"><button type="button" className="btn btn-primary" onClick={()=>void resolve(w.id,'paid')}>Отмечено выплаченным</button><button type="button" className="btn btn-secondary" onClick={()=>void resolve(w.id,'cancel')}>Отменить и вернуть</button></div>}
      </div>)}
    </section>
  </>;
}
