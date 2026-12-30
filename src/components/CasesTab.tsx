import { useCallback, useEffect, useMemo, useRef, useState, type TransitionEvent } from 'react';
import { Boxes, Gift, RotateCw, ShieldCheck, Snowflake, Wallet } from 'lucide-react';
import { ApiError, api, errorMessage } from '../api';
import { formatMoney, usdtNumber } from '../format';
import type {
  CaseInfo,
  CaseOpening,
  CasePrize,
  Currency,
  DisplayRates,
} from '../types';
import valmorovCase from '../assets/valmorov.svg';

// Геометрия ленты призов: ширина плитки и зазор должны совпадать с CSS (.case-tile / gap).
const TILE_W = 72;
const TILE_GAP = 8;
const TILE_STEP = TILE_W + TILE_GAP;
const IDLE_TILES = 26;
const REEL_TILES = 58;
const WIN_SLOT_MIN = 42;
const WIN_SLOT_MAX = 48;
// Длительность прокрута: при prefers-reduced-motion лента всё равно докручивается,
// но заметно быстрее (см. CSS-правило для .case-reel-track.is-spinning).
const SPIN_MS = 6200;
const SPIN_MS_REDUCED = 1400;

const EMPTY_PRIZES: CasePrize[] = [];
const chanceFormatter = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });

type Phase = 'idle' | 'spinning' | 'result';
type Tier = 'zero' | 'low' | 'mid' | 'high' | 'jackpot';
type ToastKind = 'info' | 'success' | 'error';

type CasesTabProps = {
  token: string;
  balance: string;
  currency: Currency;
  rates: DisplayRates;
  onBalance: (balance: string) => void;
  onRefreshMe: () => void;
  onOpenWallet: () => void;
  onToast: (text: string, kind?: ToastKind) => void;
  onApiFailure: (error: unknown) => void;
};

function prizeTier(payout: string): Tier {
  const value = usdtNumber(payout);
  if (value <= 0) return 'zero';
  if (value < 1) return 'low';
  if (value < 2) return 'mid';
  if (value < 3) return 'high';
  return 'jackpot';
}

/** Компактная подпись приза на плитке ленты: крупное значение и единица/подпись. */
function tileLabel(
  payout: string,
  currency: Currency,
  rates: DisplayRates,
): { main: string; unit: string } {
  const value = usdtNumber(payout);
  if (value <= 0) return { main: '0', unit: 'пусто' };
  if (currency === 'RUB') return { main: String(Math.round(value * rates.RUB)), unit: '₽' };
  if (currency === 'STARS') return { main: String(Math.round(value * rates.STARS)), unit: '⭐' };
  const main = value >= 1 ? value.toFixed(value % 1 === 0 ? 0 : 2) : value.toFixed(1);
  return { main, unit: 'USDT' };
}

/** Взвешенный выбор индекса приза по случайному числу из [0, 1). */
function weightedIndex(prizes: CasePrize[], random: number): number {
  const total = prizes.reduce((sum, prize) => sum + Math.max(0, prize.weight), 0);
  if (total <= 0) return prizes[0]?.index ?? 0;
  let ticket = random * total;
  for (const prize of prizes) {
    ticket -= Math.max(0, prize.weight);
    if (ticket < 0) return prize.index;
  }
  return prizes[prizes.length - 1]?.index ?? 0;
}

/** Детерминированный ГПСЧ для стартовой ленты (чтобы не дёргалась при перерисовке). */
function seededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Стартовая лента: призы в тех же пропорциях, что и шансы (чаще «ничего» и мелкие,
 * редко крупные). Это только витрина до первого прокрута.
 */
function buildIdleTiles(prizes: CasePrize[]): number[] {
  const random = seededRandom(20261230);
  return Array.from({ length: IDLE_TILES }, () => weightedIndex(prizes, random()));
}

function CaseTile({
  prize,
  isWin,
  revealed,
  currency,
  rates,
}: {
  prize: CasePrize;
  isWin: boolean;
  revealed: boolean;
  currency: Currency;
  rates: DisplayRates;
}) {
  const label = tileLabel(prize.payout, currency, rates);
  const tier = prizeTier(prize.payout);
  return (
    <div
      className={`case-tile tier-${tier}${isWin ? ' is-win' : ''}${
        isWin && revealed ? ' is-revealed' : ''
      }`}
    >
      <span className="case-tile-value">{label.main}</span>
      <span className="case-tile-unit">{label.unit}</span>
    </div>
  );
}

type Reel = {
  id: number;
  tiles: number[];
  winSlot: number;
  target: number;
};

/**
 * Раздел кейсов: кейс «Вальморов» за 1 USDT. Результат определяет сервер
 * (взвешенный розыгрыш по шансам из /api/cases), а лента лишь показывает выпавший
 * приз и останавливается на нём. Списывается и зачисляется только реальный баланс.
 */
export function CasesTab({
  token,
  balance,
  currency,
  rates,
  onBalance,
  onRefreshMe,
  onOpenWallet,
  onToast,
  onApiFailure,
}: CasesTabProps) {
  const [caseInfo, setCaseInfo] = useState<CaseInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  const [phase, setPhase] = useState<Phase>('idle');
  const [opening, setOpening] = useState<CaseOpening | null>(null);
  const [reel, setReel] = useState<Reel | null>(null);
  const [reelOffset, setReelOffset] = useState(0);
  const [reelAnimating, setReelAnimating] = useState(false);
  const [reelDuration, setReelDuration] = useState(SPIN_MS);
  const [requesting, setRequesting] = useState(false);

  const reelRef = useRef<HTMLDivElement>(null);
  const requestingRef = useRef(false);
  const spinFinishedRef = useRef(false);
  // request_id последней незавершённой попытки: повтор после сетевой ошибки не спишет дважды.
  const pendingRequestRef = useRef<{ caseId: string; requestId: string } | null>(null);

  // Загрузка кейса с сервера: цена, призы и шансы — только настоящие данные API.
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    void api
      .getCases(token)
      .then((res) => {
        if (cancelled) return;
        const found = res.cases.find((item) => item.id === 'valmorov') ?? res.cases[0] ?? null;
        if (!found || found.prizes.length === 0) {
          setCaseInfo(null);
          setLoadError('Кейс пока не настроен на сервере.');
          return;
        }
        setCaseInfo(found);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        onApiFailure(error);
        setLoadError(errorMessage(error, 'Не удалось загрузить кейс. Проверьте интернет.'));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, reloadNonce, onApiFailure]);

  const prizes = caseInfo?.prizes ?? EMPTY_PRIZES;
  const prizeByIndex = useMemo(
    () => new Map(prizes.map((prize) => [prize.index, prize])),
    [prizes],
  );
  const idleTiles = useMemo(() => buildIdleTiles(prizes), [prizes]);
  const sortedPrizes = useMemo(
    () => [...prizes].sort((a, b) => usdtNumber(a.payout) - usdtNumber(b.payout)),
    [prizes],
  );

  const finishSpin = useCallback(() => {
    if (spinFinishedRef.current) return;
    spinFinishedRef.current = true;
    setPhase('result');
  }, []);

  // Запуск ленты: сервер уже выбрал приз, лента строится так, чтобы он оказался под указателем.
  const startReel = useCallback((result: CaseOpening, info: CaseInfo) => {
    const list = info.prizes;
    if (list.length === 0) return;
    const winSlot =
      WIN_SLOT_MIN + Math.floor(Math.random() * (WIN_SLOT_MAX - WIN_SLOT_MIN + 1));
    const tiles = Array.from({ length: REEL_TILES }, () => weightedIndex(list, Math.random()));
    tiles[winSlot] = result.prize_index;

    const viewportWidth = reelRef.current?.clientWidth || 320;
    // Небольшой разброс внутри плитки: лента останавливается «живо», но всегда на выигрыше.
    const jitter = (Math.random() * 2 - 1) * TILE_W * 0.34;
    const target = -(winSlot * TILE_STEP + TILE_W / 2 - viewportWidth / 2 + jitter);
    const reduced =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    spinFinishedRef.current = false;
    setOpening(result);
    setReel({ id: Date.now(), tiles, winSlot, target });
    setReelOffset(0);
    setReelAnimating(false);
    setReelDuration(reduced ? SPIN_MS_REDUCED : SPIN_MS);
    setPhase('spinning');
  }, []);

  // Два кадра после монтирования ленты — затем включаем transition и уводим её к призу.
  useEffect(() => {
    if (phase !== 'spinning' || !reel || reelAnimating) return;
    let rafFirst = 0;
    let rafSecond = 0;
    rafFirst = window.requestAnimationFrame(() => {
      rafSecond = window.requestAnimationFrame(() => {
        setReelOffset(reel.target);
        setReelAnimating(true);
      });
    });
    return () => {
      window.cancelAnimationFrame(rafFirst);
      window.cancelAnimationFrame(rafSecond);
    };
  }, [phase, reel, reelAnimating]);

  // Страховка на случай, если transitionend не пришёл (например, вкладка была скрыта).
  useEffect(() => {
    if (phase !== 'spinning' || !reelAnimating) return;
    const timer = window.setTimeout(finishSpin, reelDuration + 450);
    return () => window.clearTimeout(timer);
  }, [phase, reelAnimating, reelDuration, finishSpin]);

  // Итог показываем один раз, когда лента остановилась.
  useEffect(() => {
    if (phase !== 'result' || !opening) return;
    if (usdtNumber(opening.payout) > 0) {
      onToast(`Выигрыш: ${formatMoney(opening.payout, currency, rates)}`, 'success');
    } else {
      onToast('В этот раз кейс пустой — попробуйте ещё раз', 'info');
    }
    // Тост только в момент остановки ленты; смена валюты не должна повторять его.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, opening]);

  const handleTrackTransitionEnd = (event: TransitionEvent<HTMLDivElement>) => {
    if (event.target !== event.currentTarget || event.propertyName !== 'transform') return;
    if (phase === 'spinning' && reelAnimating) finishSpin();
  };

  const price = caseInfo?.price ?? '1.00';
  const enoughBalance = usdtNumber(balance) + 1e-9 >= usdtNumber(price);
  const spinning = phase === 'spinning' || requesting;

  const spin = useCallback(async () => {
    if (!caseInfo || requestingRef.current || phase === 'spinning') return;
    if (usdtNumber(balance) + 1e-9 < usdtNumber(caseInfo.price)) {
      onToast('Недостаточно USDT на балансе — пополните кошелёк', 'error');
      onOpenWallet();
      return;
    }
    if (!pendingRequestRef.current || pendingRequestRef.current.caseId !== caseInfo.id) {
      pendingRequestRef.current = { caseId: caseInfo.id, requestId: crypto.randomUUID() };
    }
    const { requestId } = pendingRequestRef.current;
    requestingRef.current = true;
    setRequesting(true);
    try {
      const res = await api.openCase(token, caseInfo.id, requestId);
      pendingRequestRef.current = null;
      onBalance(res.balance);
      onRefreshMe();
      startReel(res.opening, caseInfo);
    } catch (error) {
      onApiFailure(error);
      // Явный отказ сервера (проверки, недостаточно средств) — операция не выполнена,
      // можно начинать новую. Сетевой сбой оставляет request_id для безопасного повтора.
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        pendingRequestRef.current = null;
        if (error.code === 'insufficient_funds') onRefreshMe();
      }
      onToast(errorMessage(error), 'error');
    } finally {
      requestingRef.current = false;
      setRequesting(false);
    }
  }, [
    caseInfo,
    phase,
    balance,
    token,
    onBalance,
    onRefreshMe,
    onOpenWallet,
    onToast,
    onApiFailure,
    startReel,
  ]);

  const displayTiles = reel?.tiles ?? idleTiles;
  const winSlot = reel?.winSlot ?? -1;
  const revealed = phase === 'result';
  const fallbackPrize = prizes[0] ?? null;
  const resultPayout = opening ? usdtNumber(opening.payout) : 0;

  return (
    <>
      <div className="page-head">
        <div>
          <span className="eyebrow">НАГРАДЫ</span>
          <h2>Кейсы</h2>
        </div>
        <span className="count-badge">1 кейс</span>
      </div>

      <div className="card info-card">
        <div className="info-icon info-icon-amber" aria-hidden="true">
          <Boxes size={20} />
        </div>
        <div>
          <h3>Крути кейс за 1 USDT</h3>
          <p>
            Открытие списывает цену кейса с баланса USDT. Приз выбирает сервер случайно по
            шансам, указанным ниже, — лента только показывает выпавший результат.
          </p>
        </div>
      </div>

      {loading && !caseInfo && (
        <div className="card case-state" role="status">
          <span className="spinner" aria-hidden="true" />
          <p>Загружаем кейс…</p>
        </div>
      )}

      {!loading && loadError && !caseInfo && (
        <div className="card case-state" role="alert">
          <p>{loadError}</p>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setReloadNonce((value) => value + 1)}
          >
            Повторить
          </button>
        </div>
      )}

      {caseInfo && fallbackPrize && (
        <article className="card case-card">
          <div className="case-art-wrap">
            <img
              className="case-art"
              src={valmorovCase}
              alt="Кейс «Вальморов»: новогодний снежный шар с ёлкой на красной подарочной коробке с золотой надписью «Вальморов», рядом игрушечный поезд, Санта с подарком, леденец и олень"
              loading="lazy"
            />
          </div>

          <div className="case-body">
            <div className="case-title-row">
              <div>
                <span className="case-kicker">Новогодний кейс</span>
                <h3>{caseInfo.title}</h3>
              </div>
              <span className="case-price">
                <span>Цена</span>
                <b>{formatMoney(caseInfo.price, currency, rates)}</b>
              </span>
            </div>

            <div
              className={`case-reel${phase === 'spinning' ? ' is-spinning' : ''}${
                revealed ? ' is-result' : ''
              }`}
              ref={reelRef}
              aria-hidden="true"
            >
              <div
                key={reel?.id ?? 'idle'}
                className={`case-reel-track${reelAnimating ? ' is-spinning' : ''}`}
                style={{
                  transform: `translate3d(${reelOffset}px, 0, 0)`,
                  transitionDuration: reelAnimating ? `${reelDuration}ms` : '0ms',
                }}
                onTransitionEnd={handleTrackTransitionEnd}
              >
                {displayTiles.map((prizeIndex, slot) => (
                  <CaseTile
                    key={slot}
                    prize={prizeByIndex.get(prizeIndex) ?? fallbackPrize}
                    isWin={reel !== null && slot === winSlot}
                    revealed={revealed}
                    currency={currency}
                    rates={rates}
                  />
                ))}
              </div>
              <span className="case-reel-marker" />
            </div>

            {revealed && opening && (
              <div
                className={`case-result ${resultPayout > 0 ? 'is-win' : 'is-empty'}`}
                role="status"
                aria-live="polite"
              >
                <span className="case-result-icon" aria-hidden="true">
                  {resultPayout > 0 ? <Gift size={18} /> : <Snowflake size={18} />}
                </span>
                <div>
                  <b>
                    {resultPayout > 0
                      ? `Выигрыш: ${formatMoney(opening.payout, currency, rates)}`
                      : 'В этот раз ничего'}
                  </b>
                  <p>
                    {resultPayout > 0
                      ? `Приз зачислен на баланс · открытие ${formatMoney(
                          opening.price,
                          currency,
                          rates,
                        )}`
                      : `Открытие ${formatMoney(
                          opening.price,
                          currency,
                          rates,
                        )} · в следующий раз повезёт`}
                  </p>
                </div>
              </div>
            )}

            {enoughBalance ? (
              <button
                type="button"
                className="btn btn-primary btn-block case-spin-btn"
                onClick={() => void spin()}
                disabled={spinning}
              >
                {spinning ? (
                  <>
                    <span className="spinner" aria-hidden="true" />
                    Крутим…
                  </>
                ) : (
                  <>
                    <RotateCw size={16} aria-hidden="true" />
                    {phase === 'result' ? 'Крутить ещё' : 'Крутить'} за{' '}
                    {formatMoney(caseInfo.price, currency, rates)}
                  </>
                )}
              </button>
            ) : (
              <button type="button" className="btn btn-primary btn-block" onClick={onOpenWallet}>
                <Wallet size={16} aria-hidden="true" />
                Пополнить баланс
              </button>
            )}

            <p className="case-balance-hint">
              Баланс: <b>{formatMoney(balance, currency, rates)}</b>
              {!enoughBalance && ` · для открытия нужно ${formatMoney(caseInfo.price, currency, rates)}`}
            </p>

            <div className="case-prizes">
              <div className="case-prizes-head">
                <span>Призы и шансы</span>
                <span>за открытие</span>
              </div>
              <ul aria-label="Призы кейса и шансы их выпадения">
                {sortedPrizes.map((prize) => {
                  const isZero = usdtNumber(prize.payout) <= 0;
                  const won = phase === 'result' && opening?.prize_index === prize.index;
                  return (
                    <li
                      key={prize.index}
                      className={`case-prize tier-${prizeTier(prize.payout)}${
                        won ? ' is-won' : ''
                      }`}
                    >
                      <span className="case-prize-label">
                        {isZero ? 'Ничего' : formatMoney(prize.payout, currency, rates)}
                      </span>
                      <b className="case-prize-chance">
                        {chanceFormatter.format(prize.chance)}%
                      </b>
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>
        </article>
      )}

      <div className="fair-line fair-line-card">
        <ShieldCheck size={14} />
        <span>
          Шансы и результат считает сервер криптостойким генератором случайных чисел. Лента
          лишь показывает уже выпавший приз и всегда останавливается на нём.
        </span>
      </div>
    </>
  );
}
