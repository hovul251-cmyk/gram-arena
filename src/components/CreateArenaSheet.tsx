import { useState, type FormEvent } from 'react';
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
  AppConfig,
  CreateArenaPayload,
  CreateArenaResponse,
  Currency,
  DisplayRates,
} from '../types';
import { Sheet } from './Sheet';

type CreateArenaSheetProps = {
  config: AppConfig;
  balance: string;
  currency: Currency;
  rates: DisplayRates;
  onClose: () => void;
  onCreate: (payload: CreateArenaPayload) => Promise<CreateArenaResponse>;
  onCreated: (response: CreateArenaResponse) => void;
  onOpenWallet: () => void;
};

export function CreateArenaSheet({
  config,
  balance,
  currency,
  rates,
  onClose,
  onCreate,
  onCreated,
  onOpenWallet,
}: CreateArenaSheetProps) {
  const limitMinCents = toCents(config.min_arena_stake);
  const limitMaxCents = toCents(config.max_arena_min_stake);
  const globalMaxStakeCents = toCents(config.max_stake);
  const balanceCents = toCents(balance);
  const playerOptions = [2, 3, 4, 5, 6, 7, 8].filter((count) => count <= config.max_players);

  const [title, setTitle] = useState('');
  const [minInput, setMinInput] = useState(() => centsToInput(limitMinCents));
  const [stakeInput, setStakeInput] = useState(() => centsToInput(limitMinCents));
  const [players, setPlayers] = useState(2);
  const [busy, setBusy] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  const minCents = parseCents(minInput);
  const stakeCents = parseCents(stakeInput);

  const maxStakeCents =
    minCents !== null ? Math.min(minCents * config.stake_multiplier, globalMaxStakeCents) : null;

  const minPresets = [limitMinCents, 5_00, 10_00, 25_00, 50_00, 100_00]
    .filter((cents) => cents >= limitMinCents && cents <= limitMaxCents)
    .filter((cents, index, list) => list.indexOf(cents) === index)
    .sort((a, b) => a - b);

  const stakePresetsList =
    minCents !== null && maxStakeCents !== null
      ? stakePresets(minCents, maxStakeCents, config.stake_multiplier)
      : [];

  let validationError: string | null = null;
  if (minCents === null) {
    validationError = `Укажите минимальную ставку, например ${centsToInput(limitMinCents)} или 2.50.`;
  } else if (minCents < limitMinCents) {
    validationError = `Минимальная ставка арены — не меньше ${config.min_arena_stake} USDT.`;
  } else if (minCents > limitMaxCents) {
    validationError = `Минимальная ставка арены — не больше ${config.max_arena_min_stake} USDT.`;
  } else if (stakeCents === null) {
    validationError = 'Укажите вашу ставку.';
  } else if (stakeCents < minCents) {
    validationError = 'Ваша ставка не может быть меньше минимальной.';
  } else if (maxStakeCents !== null && stakeCents > maxStakeCents) {
    validationError = `Максимальная ставка — ${centsToUsdt(maxStakeCents)} USDT (минимум × ${config.stake_multiplier}).`;
  } else if (stakeCents > balanceCents) {
    validationError = 'Недостаточно USDT на балансе.';
  }

  const shownError = serverError ?? validationError;

  const changeMin = (value: string) => {
    setMinInput(value);
    setServerError(null);
    const parsedMin = parseCents(value);
    const parsedStake = parseCents(stakeInput);
    if (parsedMin === null) return;
    const upper = Math.min(parsedMin * config.stake_multiplier, globalMaxStakeCents);
    if (parsedStake === null || parsedStake < parsedMin || parsedStake > upper) {
      setStakeInput(centsToInput(parsedMin));
    }
  };

  const changeStake = (value: string) => {
    setStakeInput(value);
    setServerError(null);
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || validationError !== null || minCents === null || stakeCents === null) return;
    setBusy(true);
    setServerError(null);
    try {
      const cleanTitle = title.trim();
      const response = await onCreate({
        title: cleanTitle || undefined,
        min_stake: centsToUsdt(minCents),
        max_players: players,
        stake: centsToUsdt(stakeCents),
      });
      onClose();
      onCreated(response);
    } catch (error) {
      setServerError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Sheet title="Новая арена" onClose={onClose}>
      <form className="sheet-form" onSubmit={submit} noValidate>
        <p className="sheet-text">
          Своя арена создаётся, когда все открытые арены заполнены. Вы сразу вносите ставку
          и занимаете первое место.
        </p>

        <label className="field">
          <span className="field-label">
            Название <em>необязательно</em>
          </span>
          <input
            type="text"
            className="text-input"
            autoComplete="off"
            maxLength={60}
            placeholder="Например, «Вечерняя арена»"
            value={title}
            onChange={(event) => {
              setTitle(event.target.value);
              setServerError(null);
            }}
          />
        </label>

        <div className="field">
          <label className="field-label" htmlFor="arena-min-stake">
            Минимальная ставка
          </label>
          <div className="amount-input">
            <input
              id="arena-min-stake"
              type="text"
              inputMode="decimal"
              autoComplete="off"
              placeholder={config.min_arena_stake}
              value={minInput}
              onChange={(event) => changeMin(event.target.value)}
            />
            <span>USDT</span>
          </div>
          <div className="chips" role="group" aria-label="Быстрый выбор минимальной ставки">
            {minPresets.map((cents) => (
              <button
                key={cents}
                type="button"
                className={`chip ${minCents === cents ? 'active' : ''}`}
                onClick={() => changeMin(centsToInput(cents))}
              >
                {centsToInput(cents)}
              </button>
            ))}
          </div>
        </div>

        <div className="field">
          <span className="field-label">Сколько игроков</span>
          <div className="segmented segmented-players" role="group" aria-label="Количество игроков">
            {playerOptions.map((count) => (
              <button
                key={count}
                type="button"
                className={players === count ? 'active' : ''}
                aria-pressed={players === count}
                onClick={() => {
                  setPlayers(count);
                  setServerError(null);
                }}
              >
                {count}
              </button>
            ))}
          </div>
        </div>

        <div className="field">
          <label className="field-label" htmlFor="arena-own-stake">
            Ваша ставка
          </label>
          <div className="amount-input">
            <input
              id="arena-own-stake"
              type="text"
              inputMode="decimal"
              autoComplete="off"
              placeholder={minInput || config.min_arena_stake}
              value={stakeInput}
              onChange={(event) => changeStake(event.target.value)}
            />
            <span>USDT</span>
          </div>
          {stakePresetsList.length > 0 && (
            <div className="chips" role="group" aria-label="Быстрый выбор вашей ставки">
              {stakePresetsList.map((cents) => (
                <button
                  key={cents}
                  type="button"
                  className={`chip ${stakeCents === cents ? 'active' : ''}`}
                  onClick={() => changeStake(centsToInput(cents))}
                >
                  {centsToInput(cents)}
                </button>
              ))}
            </div>
          )}
          {minCents !== null && maxStakeCents !== null && (
            <p className="hint">
              Другие игроки смогут войти со ставкой от {centsToUsdt(minCents)} до{' '}
              {centsToUsdt(maxStakeCents)} USDT. Чем больше ставка — тем выше шанс забрать банк.
            </p>
          )}
        </div>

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
            disabled={busy || validationError !== null}
          >
            {busy
              ? 'Создаём арену…'
              : `Создать арену · ${stakeCents !== null ? centsToUsdt(stakeCents) : '0.00'} USDT`}
          </button>
        </div>
      </form>
    </Sheet>
  );
}
