import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import {
  ArrowLeft,
  Coins,
  Crown,
  Percent,
  Trophy,
  Users,
  Wallet,
} from 'lucide-react';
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
  Participant,
} from '../types';
import { Avatar } from './Avatar';

// 10 цветов по кругу: соседние сегменты (даже при 30 игроках) всегда различимы.
const SEGMENT_COLORS = [
  '#ff3d81',
  '#ff8a3d',
  '#eab308',
  '#22c55e',
  '#14b8a6',
  '#2f8cff',
  '#6366f1',
  '#9b5cf6',
  '#ec4899',
  '#84cc16',
];
const EMPTY_WHEEL_COLORS = ['#1c2a3a', '#243649', '#1c2a3a', '#243649', '#1c2a3a', '#243649'];
const SPIN_MS = 6500;
const VIEWBOX = 320;
const CENTER = VIEWBOX / 2;
const RADIUS = 150;
const AVATAR_RADIUS_PCT = 31.5;

type Phase = 'betting' | 'spinning' | 'result';

type Segment = {
  index: number;
  start: number;
  size: number;
  color: string;
  participant: Participant | null;
};

type ArenaWheelScreenProps = {
  arena: Arena;
  balance: string;
  currency: Currency;
  rates: DisplayRates;
  /** Длительность раунда в секундах (для подсказок «раунды каждые N секунд»). */
  roundSeconds: number;
  /** Смещение часов клиента относительно сервера (мс), чтобы отсчёт не зависел от часов телефона. */
  serverOffsetMs: number;
  onClose: () => void;
  /** Игрок закрыл итог раунда — переходим к следующему раунду (или закрываем экран). */
  onResultDone: () => void;
  onJoin: (arenaId: number, stake: string) => Promise<JoinArenaResponse>;
  onOpenWallet: () => void;
  onRefreshArenas: () => void;
  onRefreshMe: () => void;
};

/**
 * Чем меньше сегмент, тем меньше аватар на кольце — так игроки помещаются
 * на окружности без наложения. Для узких сегментов (< 14°, например при 30 равных
 * ставках) аватар не рисуем: остаётся цветной сектор, а имя и шанс есть в списке ниже.
 */
function avatarSizeClass(segmentSize: number): string | null {
  if (segmentSize >= 32) return '';
  if (segmentSize >= 22) return 'is-sm';
  if (segmentSize >= 14) return 'is-xs';
  return null;
}

function buildSegments(arena: Arena): Segment[] {
  const count = arena.participants.length;
  if (count === 0) {
    const size = 360 / EMPTY_WHEEL_COLORS.length;
    return EMPTY_WHEEL_COLORS.map((color, index) => ({
      index,
      start: index * size,
      size,
      color,
      participant: null,
    }));
  }

  const weights = arena.participants.map((participant) => Math.max(toCents(participant.stake), 0));
  const total = weights.reduce((sum, weight) => sum + weight, 0);
  const shares = total > 0 ? weights : weights.map(() => 1);
  const shareTotal = total > 0 ? total : count;

  let cursor = 0;
  return arena.participants.map((participant, index) => {
    const size = (shares[index] / shareTotal) * 360;
    const segment: Segment = {
      index,
      start: cursor,
      size,
      color: SEGMENT_COLORS[index % SEGMENT_COLORS.length],
      participant,
    };
    cursor += size;
    return segment;
  });
}

/** Точка на окружности: угол 0° — верх (12 часов), положительные углы — по часовой стрелке. */
function pointOnCircle(angleDeg: number, radius: number) {
  const radians = (angleDeg * Math.PI) / 180;
  return {
    x: CENTER + radius * Math.sin(radians),
    y: CENTER - radius * Math.cos(radians),
  };
}

function segmentPath(start: number, size: number): string {
  const from = pointOnCircle(start, RADIUS);
  const to = pointOnCircle(start + size, RADIUS);
  const largeArc = size > 180 ? 1 : 0;
  return [
    `M ${CENTER} ${CENTER}`,
    `L ${from.x.toFixed(2)} ${from.y.toFixed(2)}`,
    `A ${RADIUS} ${RADIUS} 0 ${largeArc} 1 ${to.x.toFixed(2)} ${to.y.toFixed(2)}`,
    'Z',
  ].join(' ');
}

/**
 * Экран арены с колесом: обратный отсчёт, ставка, вращение и итог раунда.
 * Показывается поверх приложения после нажатия «Зайти в арену».
 */
export function ArenaWheelScreen({
  arena,
  balance,
  currency,
  rates,
  roundSeconds,
  serverOffsetMs,
  onClose,
  onResultDone,
  onJoin,
  onOpenWallet,
  onRefreshArenas,
  onRefreshMe,
}: ArenaWheelScreenProps) {
  const segments = useMemo(() => buildSegments(arena), [arena]);
  const money = (value: string | number) => formatMoney(value, currency, rates);
  const meParticipant = arena.participants.find((participant) => participant.is_me) ?? null;
  const isFull = arena.players_count >= arena.max_players;
  const isFinished = arena.status === 'finished';

  // Прогресс раунда: ставка → вращение → итог.
  const initialFinishedRef = useRef(isFinished);
  const [phase, setPhase] = useState<Phase>(isFinished ? 'result' : 'betting');
  const gradientId = `wheelShade-${arena.id}`;
  const [rotation, setRotation] = useState(0);
  const [spinning, setSpinning] = useState(false);
  const spinStartedRef = useRef(false);

  const [clockMs, setClockMs] = useState(() => Date.now() + serverOffsetMs);
  const startsAtMs = arena.starts_at ? Date.parse(arena.starts_at) : null;
  const hasCountdown = !isFinished && startsAtMs !== null && !Number.isNaN(startsAtMs);

  // Тикаем отсчёт, пока раунд не разыгран.
  useEffect(() => {
    if (isFinished || startsAtMs === null) return;
    const update = () => setClockMs(Date.now() + serverOffsetMs);
    update();
    const timer = window.setInterval(update, 200);
    return () => window.clearInterval(timer);
  }, [isFinished, startsAtMs, serverOffsetMs]);

  const remainingSeconds =
    hasCountdown && startsAtMs !== null ? Math.max(0, (startsAtMs - clockMs) / 1000) : null;
  const countdown = remainingSeconds !== null ? Math.ceil(remainingSeconds) : null;
  const isDue = hasCountdown && remainingSeconds !== null && remainingSeconds <= 0;

  // Отсчёт дошёл до нуля — просим сервер закрыть раунд (он же разыграет банк).
  const dueSignaledRef = useRef(false);
  useEffect(() => {
    if (!isDue) {
      dueSignaledRef.current = false;
      return;
    }
    if (dueSignaledRef.current) return;
    dueSignaledRef.current = true;
    onRefreshArenas();
  }, [isDue, onRefreshArenas]);

  // Одиночную ставку сервер возвращает и открывает арену заново — сообщаем игроку.
  const wasInRoundRef = useRef(Boolean(meParticipant));
  const [refunded, setRefunded] = useState(false);
  useEffect(() => {
    const inRound = arena.participants.some((participant) => participant.is_me);
    if (arena.status !== 'waiting') return;
    if (
      wasInRoundRef.current &&
      !inRound &&
      arena.players_count === 0 &&
      arena.prize_pool === '0.00'
    ) {
      setRefunded(true);
      onRefreshMe();
    }
    // После возврата арены в ожидание ставка снова доступна — можно ставить заново.
    if (refunded && inRound) setRefunded(false);
    wasInRoundRef.current = inRound;
  }, [arena, refunded, onRefreshMe]);

  // Колбэк в ref: опрос арены раз в 2 секунды не должен перезапускать/сбрасывать анимацию.
  const onRefreshMeRef = useRef(onRefreshMe);
  useEffect(() => {
    onRefreshMeRef.current = onRefreshMe;
  }, [onRefreshMe]);

  // Раунд завершён на сервере: крутим колесо и останавливаем на победителе.
  useEffect(() => {
    if (!isFinished || spinStartedRef.current) return;
    spinStartedRef.current = true;

    if (initialFinishedRef.current) {
      setPhase('result');
      return;
    }

    const winnerIndex = arena.winner?.index ?? null;
    const winnerSegment =
      winnerIndex !== null ? segments.find((segment) => segment.index === winnerIndex) : undefined;

    if (!winnerSegment) {
      setPhase('result');
      onRefreshMeRef.current();
      return;
    }

    // Случайная точка внутри сегмента победителя, чтобы колесо остановилось «живо».
    const localAngle = winnerSegment.start + winnerSegment.size * (0.25 + Math.random() * 0.5);
    const turns = 6 + Math.floor(Math.random() * 2);
    const target = turns * 360 + ((360 - (localAngle % 360)) % 360);

    setPhase('spinning');
    let rafFirst = 0;
    let rafSecond = 0;
    rafFirst = window.requestAnimationFrame(() => {
      setSpinning(true);
      rafSecond = window.requestAnimationFrame(() => {
        const rotor = document.querySelector<HTMLElement>('.wheel-rotor');
        if (rotor) {
          rotor.style.transition = 'none';
          rotor.style.transform = 'rotate(0deg)';
          void rotor.offsetHeight;
          rotor.style.transition = '';
        }
        setRotation(target);
      });
    });
    const timer = window.setTimeout(() => {
      setPhase('result');
      onRefreshMeRef.current();
    }, SPIN_MS + 200);

    return () => {
      window.cancelAnimationFrame(rafFirst);
      window.cancelAnimationFrame(rafSecond);
      window.clearTimeout(timer);
    };
    // Запускается один раз при переходе арены в finished; данные победителя и segments
    // берутся из этого же рендера. Опрос арены (новый объект arena) не должен сбрасывать таймер.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isFinished]);

  // Блокируем прокрутку страницы под полноэкранным экраном арены.
  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, []);

  // Escape закрывает экран, кроме момента вращения колеса.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || phase === 'spinning') return;
      onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [phase, onClose]);

  // Форма ставки.
  const existingCents = meParticipant ? toCents(meParticipant.stake) : 0;
  const minCents = meParticipant ? 1 : toCents(arena.min_stake);
  const maxCents = Math.max(0, toCents(arena.max_stake) - existingCents);
  const balanceCents = toCents(balance);
  const poolCents = toCents(arena.prize_pool);
  const [stakeInput, setStakeInput] = useState(() => centsToInput(minCents));
  const [betTouched, setBetTouched] = useState(false);
  const [betError, setBetError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const stakeCents = parseCents(stakeInput);
  const presets = stakePresets(minCents, maxCents, 5);

  let validationError: string | null = null;
  let fundsShortage = false;
  if (stakeInput.trim() === '') {
    validationError = 'Введите сумму ставки.';
  } else if (stakeCents === null) {
    validationError = 'Введите сумму, например 5 или 2.50.';
  } else if (stakeCents < minCents) {
    validationError = `Минимальная ставка — ${money(arena.min_stake)}.`;
  } else if (stakeCents > maxCents) {
    validationError = meParticipant
      ? `К текущей ставке можно добавить не более ${money(centsToUsdt(maxCents))}.`
      : `Максимальная ставка — ${money(arena.max_stake)}.`;
  } else if (stakeCents > balanceCents) {
    fundsShortage = true;
    validationError = `Недостаточно средств: на балансе ${money(balance)}.`;
  }
  // Ошибку показываем только после действия игрока, а не сразу при открытии арены.
  const shownError = betError ?? (betTouched ? validationError : null);
  const needsFunds = fundsShortage;
  const nextPoolCents =
    stakeCents !== null && stakeCents >= minCents && stakeCents <= maxCents
      ? poolCents + stakeCents
      : null;
  const previewChance =
    nextPoolCents !== null && nextPoolCents > 0 && stakeCents !== null
      ? ((stakeCents + existingCents) / nextPoolCents) * 100
      : null;
  const canBet =
    !busy && stakeCents !== null && validationError === null && phase === 'betting' && !isFinished;

  const submitBet = async (event: FormEvent) => {
    event.preventDefault();
    if (!canBet || stakeCents === null) return;
    setBusy(true);
    setBetError(null);
    try {
      await onJoin(arena.id, centsToUsdt(stakeCents));
      setRefunded(false);
    } catch (error) {
      setBetError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  };

  const winner = arena.winner;
  const showResultDialog = phase === 'result' && isFinished && winner !== null;

  return (
    <section className="wheel-screen" role="dialog" aria-modal="true" aria-label={`Арена «${arena.title}»`}>
      <div className="wheel-shell">
        <header className="wheel-top">
          <button
            type="button"
            className="icon-btn wheel-back"
            onClick={onClose}
            disabled={phase === 'spinning'}
            aria-label="Назад к аренам"
          >
            <ArrowLeft size={18} />
          </button>
          <div className="wheel-bank">
            <span>Всего в банке</span>
            <b>
              <Coins size={14} aria-hidden="true" />
              {money(arena.prize_pool)}
            </b>
          </div>
          <button
            type="button"
            className="balance-chip"
            onClick={onOpenWallet}
            aria-label={`Открыть кошелёк, баланс ${formatMoney(balance, currency, rates)}`}
          >
            <Wallet size={15} />
            <span>{formatMoney(balance, currency, rates)}</span>
          </button>
        </header>

        <div className="wheel-heading">
          <div className="wheel-heading-text">
            <h2>{arena.title}</h2>
            <div className="arena-tags">
              <span className="tag">Раунд {roundSeconds} сек</span>
              {meParticipant && !isFinished && <span className="tag tag-live">Вы в игре</span>}
            </div>
          </div>
          <span className="slots-badge" aria-label={`Игроков: ${arena.players_count} из ${arena.max_players}`}>
            <Users size={13} />
            {arena.players_count} / {arena.max_players}
          </span>
        </div>

        <div className="wheel-stage">
          <div className="wheel-glow" aria-hidden="true" />
          <div className="wheel-pointer" aria-hidden="true" />
          <div
            className={`wheel-rotor ${spinning ? 'is-spinning' : ''}`}
            style={{ transform: `rotate(${rotation}deg)` }}
          >
            <svg viewBox={`0 0 ${VIEWBOX} ${VIEWBOX}`} aria-hidden="true">
              <defs>
                <radialGradient id={gradientId} cx="50%" cy="50%" r="50%">
        <stop offset="52%" stopColor="#ffffff" stopOpacity="0" />
                  <stop offset="100%" stopColor="#203142" stopOpacity="0.08" />
                </radialGradient>
              </defs>
                <circle cx={CENTER} cy={CENTER} r={RADIUS + 6} fill="#dce7ee" />
              {segments.map((segment) =>
                segment.size >= 359.99 ? (
                  <circle
                    key={segment.index}
                    cx={CENTER}
                    cy={CENTER}
                    r={RADIUS}
                    fill={segment.color}
                  />
                ) : (
                  <path
                    key={segment.index}
                    d={segmentPath(segment.start, segment.size)}
                    fill={segment.color}
                    stroke="rgba(255, 255, 255, 0.85)"
                    strokeWidth="1.4"
                  />
                ),
              )}
              <circle cx={CENTER} cy={CENTER} r={RADIUS} fill={`url(#${gradientId})`} />
              <circle
                cx={CENTER}
                cy={CENTER}
                r={RADIUS + 5}
                fill="none"
                stroke="rgba(255, 255, 255, 0.24)"
                strokeWidth="6"
                pathLength={72}
                strokeDasharray="1 2"
              />
              <circle
                cx={CENTER}
                cy={CENTER}
                r={RADIUS + 8}
                fill="none"
                stroke="rgba(255, 255, 255, 0.08)"
                strokeWidth="1.5"
              />
            </svg>

            {segments.map((segment) => {
              if (!segment.participant) return null;
              const sizeClass = avatarSizeClass(segment.size);
              if (sizeClass === null) return null;
              const mid = segment.start + segment.size / 2;
              const radians = (mid * Math.PI) / 180;
              const left = 50 + AVATAR_RADIUS_PCT * Math.sin(radians);
              const top = 50 - AVATAR_RADIUS_PCT * Math.cos(radians);
              return (
                <span
                  key={segment.index}
                  className={`wheel-avatar ${sizeClass} ${segment.participant.is_me ? 'is-me' : ''}`}
                  style={{
                    left: `${left}%`,
                    top: `${top}%`,
                    borderColor: segment.color,
                  }}
                  title={
                    segment.participant.is_me ? 'Вы' : segment.participant.name
                  }
                >
                  <Avatar
                    name={segment.participant.name}
                    photoUrl={segment.participant.photo_url}
                    size="md"
                  />
                </span>
              );
            })}
          </div>

          <div className="wheel-hub">
            {phase === 'spinning' ? (
              <>
                <b className="wheel-hub-spin">Крутим</b>
                <span>Удачи!</span>
              </>
            ) : isFinished ? (
              <>
                <Trophy size={30} aria-hidden="true" />
                <span>Готово</span>
              </>
            ) : countdown !== null ? (
              <>
                <b key={countdown} className="wheel-hub-number">
                  {countdown}
                </b>
                <span>До начала игры</span>
              </>
            ) : (
              <>
                <b className="wheel-hub-wait">Ждём раунд</b>
                <span>Начало по таймеру</span>
              </>
            )}
          </div>
        </div>

        {arena.participants.length > 0 ? (
          <ul className="wheel-players" aria-label="Участники и шансы">
            {arena.participants.map((participant, index) => (
              <li
                key={`${participant.name}-${index}`}
                className={`wheel-player ${participant.is_me ? 'is-me' : ''}`}
              >
                <span
                  className="wheel-player-dot"
                  style={{ background: SEGMENT_COLORS[index % SEGMENT_COLORS.length] }}
                  aria-hidden="true"
                />
                <Avatar name={participant.name} photoUrl={participant.photo_url} size="sm" />
                <div className="wheel-player-info">
                  <b>
                    {participant.is_me ? 'Вы' : participant.name}
                    {participant.is_me && <span className="me-badge">Вы</span>}
                  </b>
                  <span>ставка {money(participant.stake)}</span>
                </div>
                <b className="wheel-player-chance">{participant.chance.toFixed(1)}%</b>
              </li>
            ))}
          </ul>
        ) : (
          <p className="wheel-empty-hint">
            Ставок пока нет. Сделайте первую до конца отсчёта — когда таймер дойдёт до нуля,
            колесо выберет победителя. Если в раунде останется один игрок, ставка вернётся.
          </p>
        )}

        {refunded && !isFinished && (
          <div className="wheel-notice" role="status">
            <b>Ставка возвращена на баланс</b>
            <span>
              В этом раунде вы остались единственным игроком — ставка вернулась. Следующий раунд
              уже идёт, можно поставить снова.
            </span>
          </div>
        )}

        {isFinished ? (
          phase === 'spinning' ? (
            <div className="wheel-panel wheel-status-panel">
              <span className="spinner" aria-hidden="true" />
              <span>Колесо крутится — победитель уже определён на сервере…</span>
            </div>
          ) : null
        ) : (isFull && !meParticipant) ? (
          <div className="wheel-panel wheel-status-panel">
            <span>Арена заполнена: {arena.players_count} из {arena.max_players}.</span>
          </div>
        ) : (
          <form className="wheel-panel wheel-bet" onSubmit={submitBet} noValidate>
            <div className="wheel-bet-head">
              <label htmlFor="wheel-stake">{meParticipant ? `Добавить к ставке (${formatMoney(meParticipant.stake, currency, rates)})` : 'Ваша ставка'}</label>
              <em>
                {meParticipant ? `Ещё до ${formatMoney(centsToUsdt(maxCents), currency, rates)}` : `от ${formatMoney(arena.min_stake, currency, rates)} до ${formatMoney(arena.max_stake, currency, rates)}`}
              </em>
            </div>
            <div className="amount-input">
              <input
                id="wheel-stake"
                type="text"
                inputMode="decimal"
                autoComplete="off"
                placeholder={arena.min_stake}
                value={stakeInput}
                aria-invalid={shownError !== null}
                onChange={(event) => {
                  setStakeInput(event.target.value);
                  setBetTouched(true);
                  setBetError(null);
                }}
              />
              <span>USDT</span>
            </div>

            {currency !== 'USDT' && stakeCents !== null && <p className="hint">Введено {formatMoney(centsToUsdt(stakeCents), currency, rates)} · сумма вводится и списывается в USDT</p>}
            <div className="chips" role="group" aria-label="Быстрый выбор ставки">
              {presets.map((cents) => (
                <button
                  key={cents}
                  type="button"
                  className={`chip ${stakeCents === cents ? 'active' : ''}`}
                  onClick={() => {
                    setStakeInput(centsToInput(cents));
                    setBetTouched(true);
                    setBetError(null);
                  }}
                >
                  {currency === 'USDT' ? centsToInput(cents) : formatMoney(centsToUsdt(cents), currency, rates)}
                </button>
              ))}
            </div>

            {previewChance !== null && (
              <div className="wheel-preview">
                <span>
                  <Percent size={13} aria-hidden="true" />
                  Ваш шанс победы: <b>{previewChance.toFixed(1)}%</b>
                </span>
                <span>
                  Банк после ставки: <b>{formatMoney(centsToUsdt(nextPoolCents ?? 0), currency, rates)}</b>
                </span>
              </div>
            )}

            {shownError && (
              <p className="form-error" role="alert">
                {shownError}
              </p>
            )}
            {needsFunds && (
              <button type="button" className="link-btn" onClick={onOpenWallet}>
                Пополнить баланс
              </button>
            )}

            <button
              type="submit"
              className="btn btn-primary btn-block"
              disabled={!canBet}
            >
              {busy
                ? 'Делаем ставку…'
                : `${meParticipant ? 'Добавить к ставке' : 'Сделать ставку'}${stakeCents !== null && validationError === null ? ` · ${formatMoney(centsToUsdt(stakeCents), currency, rates)}` : ''}`}
            </button>
            <p className="wheel-bet-hint">
              Раунды идут каждые {roundSeconds} сек. Когда отсчёт дойдёт до нуля, колесо выберет
              победителя — он заберёт весь банк. Если вы останетесь единственным игроком,
              ставка вернётся.
            </p>
          </form>
        )}
      </div>

      {showResultDialog && winner && (
        <div className="dialog-backdrop">
          <div
            className="dialog-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="wheel-result-title"
          >
            <div
              className={`dialog-icon ${winner.is_me ? 'dialog-icon-win' : 'dialog-icon-lose'}`}
              aria-hidden="true"
            >
              {winner.is_me ? <Trophy size={28} /> : <Crown size={28} />}
            </div>

            <h2 id="wheel-result-title">
              {winner.is_me ? 'Победа!' : `Колесо выбрало: ${winner.name}`}
            </h2>

            {winner.is_me ? (
              <>
                <p className="dialog-text">
                  Колесо остановилось на вас — вы забираете банк арены «{arena.title}».
                </p>
                <div className="dialog-amount positive">+{money(arena.prize_pool)}</div>
                <p className="dialog-sub">зачислено на баланс</p>
              </>
            ) : (
              <>
                <p className="dialog-text">
                  Колесо остановилось на <b>{winner.name}</b>
                  {winner.stake ? ` (ставка ${money(winner.stake)})` : ''} — банк арены
                  «{arena.title}» достаётся победителю.
                </p>
                <div className="dialog-amount">{money(arena.prize_pool)}</div>
                <p className="dialog-sub">
                  {meParticipant
                    ? `ваша ставка ${money(meParticipant.stake)}`
                    : 'вы не участвовали в этом раунде'}
                </p>
              </>
            )}

            <ul className="dialog-chances">
              {arena.participants.map((participant, index) => (
                <li
                  key={`${participant.name}-${index}`}
                  className={participant.is_me ? 'is-me' : ''}
                >
                  <span>{participant.is_me ? 'Вы' : participant.name}</span>
                  <b>
                    {money(participant.stake)} · {participant.chance.toFixed(1)}%
                  </b>
                </li>
              ))}
            </ul>

            <button type="button" className="btn btn-primary btn-block" onClick={onResultDone}>
              {winner.is_me ? 'Забрать' : 'Понятно'}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
