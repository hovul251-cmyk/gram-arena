import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Copy, ExternalLink, Gift, Lock, RefreshCw, Star } from 'lucide-react';
import { ApiError, api, errorMessage } from '../api';
import { formatDateTime, formatMoney } from '../format';
import { initTelegram } from '../telegram';
import type { Currency, DisplayRates, GiftState } from '../types';

type ToastKind = 'info' | 'success' | 'error';

type GiftDepositProps = {
  token: string;
  currency: Currency;
  rates: DisplayRates;
  onBalance: (balance: string) => void;
  onRefreshMe: () => void;
  onToast: (text: string, kind?: ToastKind) => void;
  onApiFailure: (error: unknown) => void;
};

type CheckResult =
  | { kind: 'success'; amount: string; gross: string; fee: string; stars: number; count: number }
  | { kind: 'error'; text: string };

function formatPercent(value: number): string {
  return new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(value);
}

/** Код из 8 цифр показываем парами: 1234 5678 — так проще переписать в комментарий. */
function formatGiftCode(code: string): string {
  return code.replace(/(\d{4})(?=\d)/g, '$1 ');
}

async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Буфер обмена может быть недоступен в webview — пробуем запасной способ.
  }
  try {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.top = '-1000px';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

/**
 * Пополнение баланса подарками Telegram Stars: пользователь получает цифровой
 * код, отправляет подарок на аккаунт-получатель с этим кодом в комментарии и
 * нажимает «Проверить». Зачисляет только сервер после проверки подарка в Telegram.
 */
export function GiftDeposit({
  token,
  currency,
  rates,
  onBalance,
  onRefreshMe,
  onToast,
  onApiFailure,
}: GiftDepositProps) {
  const tg = initTelegram();
  const money = (value: string | number) => formatMoney(value, currency, rates);

  const [state, setState] = useState<GiftState | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [creating, setCreating] = useState(false);
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<CheckResult | null>(null);
  const [codeCopied, setCodeCopied] = useState(false);
  const copiedTimer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (copiedTimer.current !== null) window.clearTimeout(copiedTimer.current);
    },
    [],
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    void api
      .getGiftState(token)
      .then((res) => {
        if (!cancelled) setState(res);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        onApiFailure(error);
        setLoadError(errorMessage(error, 'Не удалось загрузить оплату подарками.'));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, reloadNonce, onApiFailure]);

  const refreshState = useCallback(async () => {
    try {
      const fresh = await api.getGiftState(token);
      setState(fresh);
    } catch (error) {
      onApiFailure(error);
    }
  }, [token, onApiFailure]);

  const createCode = async () => {
    if (creating) return;
    setCreating(true);
    setResult(null);
    try {
      const res = await api.createGiftCode(token);
      setState(res);
      if (res.created) onToast('Код для комментария создан', 'success');
    } catch (error) {
      onApiFailure(error);
      setResult({ kind: 'error', text: errorMessage(error, 'Не удалось получить код.') });
      if (error instanceof ApiError && (error.code === 'gift_code_expired' || error.code === 'gift_code_missing')) {
        void refreshState();
      }
    } finally {
      setCreating(false);
    }
  };

  const checkGift = async () => {
    if (checking) return;
    setChecking(true);
    setResult(null);
    try {
      const res = await api.checkGift(token);
      setState(res);
      onBalance(res.balance);
      onRefreshMe();
      const summary: CheckResult = {
        kind: 'success',
        amount: res.amount,
        gross: res.gross,
        fee: res.fee,
        stars: res.stars,
        count: res.credits.length,
      };
      setResult(summary);
      onToast(`Подарок зачислен: +${money(res.amount)}`, 'success');
    } catch (error) {
      onApiFailure(error);
      setResult({ kind: 'error', text: errorMessage(error, 'Не удалось проверить подарок.') });
      if (error instanceof ApiError && (error.code === 'gift_code_expired' || error.code === 'gift_code_missing')) {
        void refreshState();
      }
    } finally {
      setChecking(false);
    }
  };

  const copyCode = async (code: string) => {
    const ok = await copyToClipboard(code);
    if (!ok) {
      onToast('Не удалось скопировать код — перепишите его вручную', 'error');
      return;
    }
    setCodeCopied(true);
    onToast('Код скопирован', 'success');
    if (copiedTimer.current !== null) window.clearTimeout(copiedTimer.current);
    copiedTimer.current = window.setTimeout(() => setCodeCopied(false), 2200);
  };

  const targetLabel = state?.target_username
    ? `@${state.target_username}`
    : state?.target
      ? `ID ${state.target}`
      : '';
  const targetUrl = state?.target_username ? `https://t.me/${state.target_username}` : null;
  const activeCode = state?.active_code ?? null;
  const credits = state?.recent_credits ?? [];

  return (
    <section className="gift-section" aria-label="Пополнение подарками Telegram" aria-busy={loading}>
      <div className="gift-head">
        <span className="gift-head-icon" aria-hidden="true">
          <Gift size={16} />
        </span>
        <h3>Пополнение подарками Telegram</h3>
      </div>

      {loading && !state ? (
        <div className="gift-state" role="status">
          <span className="spinner" aria-hidden="true" />
          <p>Проверяем настройки подарков…</p>
        </div>
      ) : null}

      {!loading && loadError && !state ? (
        <div className="gift-state" role="alert">
          <p>{loadError}</p>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setReloadNonce((value) => value + 1)}
          >
            <RefreshCw size={14} aria-hidden="true" />
            Повторить
          </button>
        </div>
      ) : null}

      {state && !state.enabled && (
        <div className="sheet-note">
          <Lock size={14} />
          <p>
            Оплата подарками временно недоступна: на сервере не настроен приём подарков
            Telegram.
          </p>
        </div>
      )}

      {state && state.enabled && !state.linked && (
        <div className="sheet-note">
          <Lock size={14} />
          <p>
            Оплата подарками доступна после входа через Telegram: откройте Arena внутри
            Telegram, чтобы привязать аккаунт.
          </p>
        </div>
      )}

      {state && state.enabled && state.linked && (
        <>
          <ol className="gift-steps">
            <li>
              Получите код и отправьте подарок на аккаунт{' '}
              <b>{targetLabel || 'получателя'}</b>
              {targetLabel ? '' : ' (указан в настройках сервера)'}.
            </li>
            <li>
              В комментарии к подарку укажите код из 8 цифр. Без комментария с кодом подарок
              не засчитывается.
            </li>
            <li>
              Вернитесь сюда и нажмите «Проверить подарок» — бот проверит отправителя,
              комментарий, дату и что подарок ещё не зачислялся.
            </li>
          </ol>

          <div className="gift-rate" aria-label="Курс зачисления">
            <span>
              <Star size={13} aria-hidden="true" /> {formatPercent(state.stars_per_usdt)} ⭐ = 1
              USDT
            </span>
            <span>комиссия сервиса {formatPercent(state.fee_percent)}%</span>
          </div>

          {targetLabel && (
            <div className="gift-target">
              <div>
                <span>Аккаунт для подарка</span>
                <b>{targetLabel}</b>
                {state.target_username && state.target && (
                  <small>ID {state.target}</small>
                )}
              </div>
              {targetUrl && (
                <button
                  type="button"
                  className="btn btn-secondary gift-target-btn"
                  onClick={() => tg.openExternal(targetUrl)}
                >
                  <ExternalLink size={14} aria-hidden="true" />
                  Открыть
                </button>
              )}
            </div>
          )}

          {activeCode ? (
            <div className="gift-code" aria-label="Код для комментария к подарку">
              <span>Ваш код для комментария</span>
              <div className="gift-code-row">
                <b className="gift-code-value">{formatGiftCode(activeCode.code)}</b>
                <button
                  type="button"
                  className="btn btn-secondary gift-copy-btn"
                  onClick={() => void copyCode(activeCode.code)}
                >
                  {codeCopied ? (
                    <Check size={14} aria-hidden="true" />
                  ) : (
                    <Copy size={14} aria-hidden="true" />
                  )}
                  {codeCopied ? 'Скопировано' : 'Копировать'}
                </button>
              </div>
              {activeCode.expires_at && (
                <small>Действует до {formatDateTime(activeCode.expires_at)} · можно оплатить несколько подарков</small>
              )}
            </div>
          ) : (
            <button
              type="button"
              className="btn btn-primary btn-block"
              onClick={() => void createCode()}
              disabled={creating}
            >
              {creating ? (
                <>
                  <span className="spinner" aria-hidden="true" />
                  Создаём код…
                </>
              ) : (
                <>
                  <Star size={16} aria-hidden="true" />
                  Получить код
                </>
              )}
            </button>
          )}

          {activeCode && (
            <button
              type="button"
              className="btn btn-primary btn-block gift-check-btn"
              onClick={() => void checkGift()}
              disabled={checking}
            >
              {checking ? (
                <>
                  <span className="spinner" aria-hidden="true" />
                  Проверяем подарок…
                </>
              ) : (
                <>
                  <RefreshCw size={16} aria-hidden="true" />
                  Проверить подарок
                </>
              )}
            </button>
          )}

          {result && (
            <div
              className={`gift-result ${result.kind === 'success' ? 'is-success' : 'is-error'}`}
              role="status"
              aria-live="polite"
            >
              {result.kind === 'success' ? (
                <>
                  <b>
                    <Check size={15} aria-hidden="true" /> Зачислено +{money(result.amount)}
                  </b>
                  <span>
                    {result.count > 1 ? `Подарков: ${result.count} · ` : ''}
                    {result.stars} ⭐ · стоимость {money(result.gross)} · комиссия{' '}
                    {money(result.fee)}
                    {currency !== 'USDT' ? ` · на баланс ${result.amount} USDT` : ''}
                  </span>
                </>
              ) : (
                <>
                  <b>Подарок не зачислен</b>
                  <span>{result.text}</span>
                </>
              )}
            </div>
          )}

          <p className="hint">
            Подарок должен быть отправлен на указанный аккаунт именно с вашего
            Telegram-аккаунта и после получения кода. На баланс зачисляется стоимость
            подарка в USDT за вычетом комиссии {formatPercent(state.fee_percent)}%. Один и
            тот же подарок нельзя зачислить дважды.
          </p>

          {credits.length > 0 && (
            <div className="gift-credits">
              <span className="gift-credits-title">Последние зачисления за подарки</span>
              <ul>
                {credits.slice(0, 5).map((item) => (
                  <li key={item.id} className="gift-credit-row">
                    <span className="gift-credit-emoji" aria-hidden="true">
                      {item.emoji || '🎁'}
                    </span>
                    <span className="gift-credit-text">
                      <b>+{money(item.credit)}</b>
                      <small>
                        {item.stars} ⭐
                        {item.send_date ? ` · ${formatDateTime(item.send_date)}` : ''}
                      </small>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}
