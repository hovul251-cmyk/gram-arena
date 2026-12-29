import { useState, type FormEvent } from 'react';
import { Coins, Percent, TrendingUp } from 'lucide-react';
import { errorMessage } from '../api';
import {
  centsToInput,
  centsToUsdt,
  formatMoney,
  parseCents,
  stakePresets,
  toCents,
} from '../format';
import type {
  Arena,
  Currency,
  DisplayRates,
  JoinArenaResponse,
} from '../types';
import { Sheet } from './Sheet';

type JoinSheetProps = {
  arena: Arena;
  balance: string;
  currency: Currency;
  rates: DisplayRates;
  onClose: () => void;
  onJoin: (arenaId: number, stake: string) => Promise<JoinArenaResponse>;
  onJoined: (response: JoinArenaResponse) => void;
  onOpenWallet: () => void;
};

export function JoinSheet({
  arena,
  balance,
  currency,
  rates,
  onClose,
  onJoin,
  onJoined,
  onOpenWallet,
}: JoinSheetProps) {
  const [stakeInput, setStakeInput] = useState(() => centsToInput(toCents(arena.min_stake)));
  const [busy, setBusy] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  const minCents = toCents(arena.min_stake);
  const maxCents = toCents(arena.max_stake);
  const balanceCents = toCents(balance);
  const poolCents = toCents(arena.prize_pool);
  const stakeCents = parseCents(stakeInput);

  const presets = stakePresets(minCents, maxCents, 5);

  let validationError: string | null = null;
  if (stakeInput.trim() !== '' && stakeCents === null) {
    validationError = 'Введите сумму, например 5 или 2.50.';
  } else if (stakeCents !== null && stakeCents < minCents) {
    validationError = `Минимальная ставка — ${arena.min_stake} USDT.`;
  } else if (stakeCents !== null && stakeCents > maxCents) {
    validationError = `Максимальная ставка — ${arena.max_stake} USDT.`;
  } else if (stakeCents !== null && stakeCents > balanceCents) {
    validationError = 'Недостаточно USDT на балансе.';
  }

  const isLastPlayer = arena.players_count + 1 >= arena.max_players;
  const nextPoolCents = stakeCents !== null ? poolCents + stakeCents : null;
  const chance =
    stakeCents !== null && nextPoolCents !== null && nextPoolCents > 0
      ? (stakeCents / nextPoolCents) * 100
      : null;
  const canPreview = stakeCents !== null && validationError === null && nextPoolCents !== null;
  const shownError = serverError ?? validationError;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || stakeCents === null || validationError !== null) return;
    setBusy(true);
    setServerError(null);
    try {
      const response = await onJoin(arena.id, centsToUsdt(stakeCents));
      onClose();
      onJoined(response);
    } catch (error) {
      setServerError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Sheet title="Вход в арену" onClose={onClose}>
      <form className="sheet-form" onSubmit={submit} noValidate>
        <div className="sheet-summary">
          <b>{arena.title}</b>
          <span>
            Ставка от {arena.min_stake} до {arena.max_stake} USDT · банк {arena.prize_pool} USDT
          </span>
        </div>

        <label className="field">
          <span className="field-label">Ваша ставка</span>
          <div className="amount-input">
            <input
              type="text"
              inputMode="decimal"
              autoComplete="off"
              placeholder={arena.min_stake}
              value={stakeInput}
              aria-invalid={shownError !== null}
              onChange={(event) => {
                setStakeInput(event.target.value);
                setServerError(null);
              }}
            />
            <span>USDT</span>
          </div>
        </label>

        <div className="chips" role="group" aria-label="Быстрый выбор ставки">
          {presets.map((cents) => (
            <button
              key={cents}
              type="button"
              className={`chip ${stakeCents === cents ? 'active' : ''}`}
              onClick={() => {
                setStakeInput(centsToInput(cents));
                setServerError(null);
              }}
            >
              {centsToInput(cents)}
            </button>
          ))}
        </div>

        {canPreview && nextPoolCents !== null && chance !== null && (
          <div className="preview-card">
            <div className="preview-row">
              <span>
                <Coins size={14} /> Банк после входа
              </span>
              <b>{centsToUsdt(nextPoolCents)} USDT</b>
            </div>
            <div className="preview-row">
              <span>
                <Percent size={14} /> Ваш шанс победы
              </span>
              <b>{chance.toFixed(1)}%</b>
            </div>
            <div className="preview-row">
              <span>
                <TrendingUp size={14} /> Выигрыш при победе
              </span>
              <b className="positive">{centsToUsdt(nextPoolCents)} USDT</b>
            </div>
            {currency !== 'USDT' && (
              <p className="preview-note">
                ≈ {formatMoney(centsToUsdt(nextPoolCents), currency, rates)} по курсу отображения
              </p>
            )}
          </div>
        )}

        {canPreview && isLastPlayer && (
          <p className="sheet-text small">
            Вы — последний игрок: розыгрыш пройдёт сразу после входа.
          </p>
        )}

        {shownError && (
          <p className="form-error" role="alert">
            {shownError}
          </p>
        )}

        {validationError === 'Недостаточно USDT на балансе.' && (
          <button type="button" className="link-btn" onClick={onOpenWallet}>
            Пополнить баланс
          </button>
        )}

        <div className="sheet-footer">
          <div className="balance-line">
            <span>Доступно</span>
            <b>{formatMoney(balance, currency, rates)}</b>
          </div>
          <button
            type="submit"
            className="btn btn-primary btn-block"
            disabled={busy || stakeCents === null || validationError !== null}
          >
            {busy
              ? 'Входим…'
              : `Войти · ${stakeCents !== null ? centsToUsdt(stakeCents) : '0.00'} USDT`}
          </button>
        </div>
      </form>
    </Sheet>
  );
}
