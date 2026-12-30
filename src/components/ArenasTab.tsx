import { useEffect, useState } from 'react';
import {
  Crown,
  Plus,
  RefreshCw,
  ShieldCheck,
  Swords,
  Timer,
  Trophy,
  Users,
} from 'lucide-react';
import { formatMoney, formatShortDate } from '../format';
import type { Arena, ArenasResponse, Currency, DisplayRates, Participant } from '../types';
import { Avatar } from './Avatar';

type ArenasTabProps = {
  arenas: ArenasResponse;
  currency: Currency;
  rates: DisplayRates;
  /** Длительность раунда в секундах: новая общая арена стартует каждые `roundSeconds` секунд. */
  roundSeconds: number;
  /** Смещение часов клиента относительно сервера (мс) — для честного отсчёта раунда. */
  serverOffsetMs: number;
  refreshing: boolean;
  onRefresh: () => void;
  /** Тихий запрос списка, когда таймер раунда дошёл до нуля. */
  onRoundDue: () => void;
  /** Открывает экран колеса выбранной арены. */
  onOpenArena: (arenaId: number) => void;
};

function arenasWord(count: number): string {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return 'арена';
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'арены';
  return 'арен';
}

/** Таймер до границы раунда и полоса прогресса; по нулю один раз просит обновить список. */
function RoundProgress({
  startsAt,
  roundSeconds,
  serverOffsetMs,
  onDue,
}: {
  startsAt: string | null;
  roundSeconds: number;
  serverOffsetMs: number;
  onDue: () => void;
}) {
  const target = startsAt ? Date.parse(startsAt) : NaN;
  const [nowMs, setNowMs] = useState(() => Date.now() + serverOffsetMs);

  useEffect(() => {
    if (Number.isNaN(target)) return;
    const update = () => setNowMs(Date.now() + serverOffsetMs);
    update();
    const timer = window.setInterval(update, 250);
    return () => window.clearInterval(timer);
  }, [target, serverOffsetMs]);

  const remainingMs = Number.isNaN(target) ? 0 : target - nowMs;
  const isDue = !Number.isNaN(target) && remainingMs <= 0;

  // Сервер закрывает раунд лениво (при любом запросе). Когда таймер дошёл до нуля,
  // мягко опрашиваем сервер, пока он не вернёт следующий раунд.
  useEffect(() => {
    if (!isDue) return;
    onDue();
    const retry = window.setInterval(onDue, 900);
    return () => window.clearInterval(retry);
  }, [isDue, onDue]);

  if (Number.isNaN(target)) return null;

  const totalMs = Math.max(roundSeconds, 1) * 1000;
  const remainingSeconds = Math.max(0, Math.ceil(remainingMs / 1000));
  const progress = Math.min(100, Math.max(0, (remainingMs / totalMs) * 100));

  return (
    <div
      className={`arena-round ${remainingSeconds <= 5 ? 'is-soon' : ''}`}
      aria-label={`До начала раунда ${remainingSeconds} сек`}
    >
      <div className="arena-round-head">
        <span>
          <Timer size={13} aria-hidden="true" />
          До начала раунда
        </span>
        <b>{remainingSeconds} сек</b>
      </div>
      <div className="arena-round-bar" aria-hidden="true">
        <span style={{ width: `${progress}%` }} />
      </div>
    </div>
  );
}

function ParticipantRow({
  name,
  username,
  photoUrl,
  stake,
  chance,
  isMe,
  showChance,
  currency,
  rates,
}: {
  name: string;
  username: string | null;
  photoUrl: string | null;
  stake: string;
  chance: number;
  isMe: boolean;
  showChance: boolean;
  currency: Currency;
  rates: DisplayRates;
}) {
  return (
    <li className={`participant ${isMe ? 'participant-me' : ''}`}>
      <Avatar name={name} photoUrl={photoUrl} />
      <div className="participant-info">
        <b>
          {name}
          {isMe && <span className="me-badge">Вы</span>}
        </b>
        {username && <span>@{username}</span>}
      </div>
      <div className="participant-stake">
        <b>{formatMoney(stake, currency, rates)}</b>
        {showChance && <span>{chance.toFixed(1)}%</span>}
      </div>
    </li>
  );
}

function OpenArenaCard({
  arena,
  currency,
  rates,
  roundSeconds,
  serverOffsetMs,
  onOpen,
  onRoundDue,
}: {
  arena: Arena;
  currency: Currency;
  rates: DisplayRates;
  roundSeconds: number;
  serverOffsetMs: number;
  onOpen: () => void;
  onRoundDue: () => void;
}) {
  const freeSlots = Math.max(arena.max_players - arena.players_count, 0);
  const alreadyIn = arena.participants.some((participant) => participant.is_me);
  const showChance = Number(arena.prize_pool) > 0;

  return (
    <article className="card arena-card">
      <div className="arena-top">
        <div className="arena-title-wrap">
          <h3>{arena.title}</h3>
          <div className="arena-tags">
            <span className="tag">Раунд каждые {roundSeconds} сек</span>
            <span className="tag">До {arena.max_players} игроков</span>
          </div>
        </div>
        <span
          className="slots-badge"
          aria-label={`Игроков: ${arena.players_count} из ${arena.max_players}`}
        >
          <Users size={13} />
          {arena.players_count} / {arena.max_players}
        </span>
      </div>

      <RoundProgress
        startsAt={arena.starts_at}
        roundSeconds={roundSeconds}
        serverOffsetMs={serverOffsetMs}
        onDue={onRoundDue}
      />

      <div className="arena-stats">
        <div>
          <span>Ставка</span>
          <b>
            {formatMoney(arena.min_stake, currency, rates)} – {formatMoney(arena.max_stake, currency, rates)}
          </b>
        </div>
        <div>
          <span>Банк</span>
          <b className="positive">{formatMoney(arena.prize_pool, currency, rates)}</b>
        </div>
      </div>

      <ul className="participants arena-participants" aria-label="Участники текущего раунда">
        {arena.participants.map((participant, index) => (
          <ParticipantRow
            key={`${participant.name}-${index}`}
            name={participant.name}
            username={participant.username}
            photoUrl={participant.photo_url}
            stake={participant.stake}
            chance={participant.chance}
            isMe={participant.is_me}
            showChance={showChance}
            currency={currency}
            rates={rates}
          />
        ))}
        {freeSlots > 0 && (
          <li className="participant participant-empty">
            <span className="avatar-chip avatar-empty" aria-hidden="true">
              <Plus size={14} />
            </span>
            <div className="participant-info">
              {arena.participants.length === 0 ? (
                <>
                  <b>Ставок пока нет</b>
                  <span>Свободно мест: {freeSlots} — сделайте первую</span>
                </>
              ) : (
                <>
                  <b>Свободно мест: {freeSlots}</b>
                  <span>Можно присоединиться до конца отсчёта</span>
                </>
              )}
            </div>
          </li>
        )}
      </ul>

      <button type="button" className="btn btn-primary btn-block" onClick={onOpen}>
        {alreadyIn ? 'Зайти в арену · вы в игре' : 'Зайти в арену'}
      </button>
      {alreadyIn ? (
        <p className="arena-footnote">
          Ваша ставка уже в банке. Раунд начнётся автоматически, когда таймер дойдёт до нуля.
        </p>
      ) : showChance ? (
        <p className="arena-footnote">
          Шанс победы зависит от вашей доли в банке: чем больше ставка — тем он выше.
        </p>
      ) : null}
    </article>
  );
}

function RecentArenaCard({
  arena,
  currency,
  rates,
}: {
  arena: Arena;
  currency: Currency;
  rates: DisplayRates;
}) {
  const winner = arena.winner;
  const winnerParticipant =
    winner && winner.index !== null ? arena.participants[winner.index] : undefined;
  const meParticipant = arena.participants.find((participant) => participant.is_me);

  // В одном раунде может быть до 30 участников — в карточке показываем только первых
  // (победителя, вас и ещё несколько), остальных сворачиваем в «ещё N».
  const ordered: Participant[] = [];
  if (winnerParticipant) ordered.push(winnerParticipant);
  if (meParticipant && meParticipant !== winnerParticipant) ordered.push(meParticipant);
  for (const participant of arena.participants) {
    if (ordered.length >= 5) break;
    if (!ordered.includes(participant)) ordered.push(participant);
  }
  const shown = ordered.slice(0, 5);
  const restCount = arena.participants.length - shown.length;

  return (
    <article className={`card recent-card ${winner?.is_me ? 'recent-card-win' : ''}`}>
      <div className={`recent-icon ${winner?.is_me ? 'recent-icon-win' : ''}`} aria-hidden="true">
        {winner?.is_me ? <Trophy size={17} /> : <Crown size={17} />}
      </div>
      <div className="recent-body">
        <b>
          {winner?.is_me ? 'Ваша победа' : `Победил ${winner?.name ?? 'игрок'}`}
        </b>
        <span>
          {arena.title} · банк {formatMoney(arena.prize_pool, currency, rates)}
          {winner ? ` · ставка победителя ${formatMoney(winner.stake, currency, rates)}` : ''}
        </span>
        <div className="recent-chances">
          {shown.map((participant, index) => (
            <span
              key={`${participant.name}-${index}`}
              className={`mini-chip ${participant.is_me ? 'mini-chip-me' : ''} ${
                participant === winnerParticipant ? 'mini-chip-winner' : ''
              }`}
            >
              {participant.is_me ? 'Вы' : participant.name}:{' '}
              {formatMoney(participant.stake, currency, rates)} ·{' '}
              {participant.chance.toFixed(1)}%
            </span>
          ))}
          {restCount > 0 && <span className="mini-chip">ещё {restCount}</span>}
        </div>
      </div>
      <time className="recent-date" dateTime={arena.finished_at ?? undefined}>
        {formatShortDate(arena.finished_at)}
      </time>
    </article>
  );
}

export function ArenasTab({
  arenas,
  currency,
  rates,
  roundSeconds,
  serverOffsetMs,
  refreshing,
  onRefresh,
  onRoundDue,
  onOpenArena,
}: ArenasTabProps) {
  const current = arenas.open[0] ?? null;
  const maxPlayers = current?.max_players ?? 30;
  const inRound = Boolean(current?.participants.some((participant) => participant.is_me));

  return (
    <>
      <div className="page-head">
        <div>
          <span className="eyebrow">PVP</span>
          <h2>Батлы</h2>
        </div>
        <div className="page-head-actions">
          <span className="count-badge">
            {arenas.open.length} {arenasWord(arenas.open.length)}
          </span>
          <button
            type="button"
            className="icon-btn icon-btn-ghost"
            onClick={onRefresh}
            aria-label="Обновить арену"
            disabled={refreshing}
          >
            <RefreshCw size={16} className={refreshing ? 'spin' : ''} />
          </button>
        </div>
      </div>

      <div className="card info-card">
        <div className="info-icon" aria-hidden="true">
          <Swords size={20} />
        </div>
        <div>
          <h3>Как работает колесо</h3>
          <p>
            Одна общая арена до {maxPlayers} игроков, новый раунд — каждые {roundSeconds} секунд.
            Нажмите «Зайти в арену» и сделайте ставку до конца отсчёта. Когда таймер дойдёт до
            нуля, сервер разыграет банк: колесо остановится на победителе, и он заберёт весь банк.
            Шанс победы равен доле ставки в банке; если вы останетесь единственным игроком,
            ставка вернётся.
          </p>
        </div>
      </div>

      {current ? (
        <>
          <div className="section-title">
            <h3>Открытые арены</h3>
            {inRound && <span className="section-note">Вы в игре</span>}
          </div>
          <div className="arena-list">
            <OpenArenaCard
              arena={current}
              currency={currency}
              rates={rates}
              roundSeconds={roundSeconds}
              serverOffsetMs={serverOffsetMs}
              onOpen={() => onOpenArena(current.id)}
              onRoundDue={onRoundDue}
            />
          </div>
        </>
      ) : (
        <div className="empty-card">
          <div className="empty-icon" aria-hidden="true">
            <Swords size={24} />
          </div>
          <h3>Открытых арен нет</h3>
          <p>Обновите список чуть позже — общая арена появится здесь.</p>
        </div>
      )}

      {arenas.recent.length > 0 && (
        <>
          <div className="section-title">
            <h3>Недавние результаты</h3>
            <span className="section-note">честный розыгрыш на сервере</span>
          </div>
          <div className="recent-list">
            {arenas.recent.map((arena) => (
              <RecentArenaCard key={arena.id} arena={arena} currency={currency} rates={rates} />
            ))}
          </div>
        </>
      )}

      <div className="fair-line fair-line-card">
        <ShieldCheck size={14} />
        <span>
          Раунды идут каждые {roundSeconds} секунд по общему расписанию. Ставки списываются с
          баланса, банк и победитель считаются на сервере; шанс победы пропорционален ставке.
        </span>
      </div>
    </>
  );
}
