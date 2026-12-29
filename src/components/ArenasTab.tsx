import { useState } from 'react';
import {
  Crown,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Swords,
  Trophy,
  Users,
} from 'lucide-react';
import { formatShortDate } from '../format';
import type {
  Arena,
  ArenasResponse,
  Currency,
  DisplayRates,
  JoinArenaResponse,
} from '../types';
import { Avatar } from './Avatar';
import { JoinSheet } from './JoinSheet';
import { Sheet } from './Sheet';

type ArenasTabProps = {
  arenas: ArenasResponse;
  balance: string;
  currency: Currency;
  rates: DisplayRates;
  refreshing: boolean;
  onRefresh: () => void;
  onJoin: (arenaId: number, stake: string) => Promise<JoinArenaResponse>;
  onJoined: (response: JoinArenaResponse) => void;
  onOpenCreate: () => void;
  onOpenWallet: () => void;
};

function arenaTags(arena: Arena) {
  return (
    <>
      {arena.is_seed && <span className="tag">Стартовая</span>}
      {arena.created_by_me && <span className="tag tag-own">Ваша</span>}
    </>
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
}: {
  name: string;
  username: string | null;
  photoUrl: string | null;
  stake: string;
  chance: number;
  isMe: boolean;
  showChance: boolean;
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
        <b>{stake} USDT</b>
        {showChance && <span>{chance.toFixed(1)}%</span>}
      </div>
    </li>
  );
}

function OpenArenaCard({
  arena,
  onJoinClick,
}: {
  arena: Arena;
  onJoinClick: () => void;
}) {
  const freeSlots = Math.max(arena.max_players - arena.players_count, 0);
  const alreadyIn = arena.participants.some((participant) => participant.is_me);
  const showChance = Number(arena.prize_pool) > 0;

  return (
    <article className="card arena-card">
      <div className="arena-top">
        <div className="arena-title-wrap">
          <h3>{arena.title}</h3>
          <div className="arena-tags">{arenaTags(arena)}</div>
        </div>
        <span className="slots-badge" aria-label={`Игроков: ${arena.players_count} из ${arena.max_players}`}>
          <Users size={13} />
          {arena.players_count} / {arena.max_players}
        </span>
      </div>

      <div className="arena-stats">
        <div>
          <span>Ставка</span>
          <b>
            {arena.min_stake} – {arena.max_stake} USDT
          </b>
        </div>
        <div>
          <span>Банк</span>
          <b className="positive">{arena.prize_pool} USDT</b>
        </div>
      </div>

      <ul className="participants">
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
          />
        ))}
        {Array.from({ length: freeSlots }).map((_, index) => (
          <li key={`free-${index}`} className="participant participant-empty">
            <span className="avatar-chip avatar-sm avatar-empty" aria-hidden="true">
              <Plus size={14} />
            </span>
            <div className="participant-info">
              <span>Свободное место</span>
            </div>
          </li>
        ))}
      </ul>

      <button
        type="button"
        className="btn btn-primary btn-block"
        onClick={onJoinClick}
        disabled={alreadyIn}
      >
        {alreadyIn ? 'Вы уже участвуете' : 'Войти в арену'}
      </button>
      {showChance && !alreadyIn && (
        <p className="arena-footnote">
          Шанс победы зависит от вашей доли в банке: чем больше ставка — тем он выше.
        </p>
      )}
    </article>
  );
}

function RecentArenaCard({ arena }: { arena: Arena }) {
  const winner = arena.winner;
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
          {arena.title} · банк {arena.prize_pool} USDT
          {winner ? ` · ставка победителя ${winner.stake} USDT` : ''}
        </span>
        <div className="recent-chances">
          {arena.participants.map((participant, index) => (
            <span
              key={`${participant.name}-${index}`}
              className={`mini-chip ${participant.is_me ? 'mini-chip-me' : ''}`}
            >
              {participant.is_me ? 'Вы' : participant.name}: {participant.stake} USDT ·{' '}
              {participant.chance.toFixed(1)}%
            </span>
          ))}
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
  balance,
  currency,
  rates,
  refreshing,
  onRefresh,
  onJoin,
  onJoined,
  onOpenCreate,
  onOpenWallet,
}: ArenasTabProps) {
  const [joinTargetId, setJoinTargetId] = useState<number | null>(null);
  const joinArena =
    joinTargetId !== null ? arenas.open.find((arena) => arena.id === joinTargetId) ?? null : null;
  const myOpenArenas = arenas.open.filter((arena) =>
    arena.participants.some((participant) => participant.is_me),
  ).length;

  return (
    <>
      <div className="page-head">
        <div>
          <span className="eyebrow">PVP</span>
          <h2>Батлы</h2>
        </div>
        <div className="page-head-actions">
          <span className="count-badge">{arenas.open.length} открыто</span>
          <button
            type="button"
            className="icon-btn icon-btn-ghost"
            onClick={onRefresh}
            aria-label="Обновить список арен"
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
          <h3>Как работает батл</h3>
          <p>
            Игроки объединяют ставки в общий банк. Когда арена заполнена, сервер случайно
            выбирает победителя: шанс каждого равен его доле в банке.
          </p>
        </div>
      </div>

      {arenas.open.length > 0 ? (
        <>
          <div className="section-title">
            <h3>Открытые арены</h3>
            {myOpenArenas > 0 && <span className="section-note">Вы участвуете в {myOpenArenas}</span>}
          </div>
          <div className="arena-list">
            {arenas.open.map((arena) => (
              <OpenArenaCard
                key={arena.id}
                arena={arena}
                onJoinClick={() => setJoinTargetId(arena.id)}
              />
            ))}
          </div>
          {arenas.can_create && (
            <button type="button" className="btn btn-secondary btn-block create-cta" onClick={onOpenCreate}>
              <Plus size={17} />
              Создать свою арену
            </button>
          )}
        </>
      ) : arenas.can_create ? (
        <div className="empty-card create-empty">
          <div className="empty-icon" aria-hidden="true">
            <Sparkles size={24} />
          </div>
          <h3>Все арены заполнены</h3>
          <p>
            Сейчас нет открытых арен. Создайте свою: задайте минимальную ставку, число
            игроков и внесите свою ставку — остальные смогут присоединиться.
          </p>
          <button type="button" className="btn btn-primary create-empty-btn" onClick={onOpenCreate}>
            <Plus size={17} />
            Создать арену
          </button>
        </div>
      ) : (
        <div className="empty-card">
          <div className="empty-icon" aria-hidden="true">
            <Swords size={24} />
          </div>
          <h3>Открытых арен нет</h3>
          <p>Обновите список чуть позже — арены появятся здесь.</p>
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
              <RecentArenaCard key={arena.id} arena={arena} />
            ))}
          </div>
        </>
      )}

      <div className="fair-line fair-line-card">
        <ShieldCheck size={14} />
        <span>
          Ставки списываются с баланса, банк и победитель считаются на сервере. Создать свою
          арену можно, когда все открытые арены заполнены.
        </span>
      </div>

      {joinTargetId !== null &&
        (joinArena ? (
          <JoinSheet
            key={joinArena.id}
            arena={joinArena}
            balance={balance}
            currency={currency}
            rates={rates}
            onClose={() => setJoinTargetId(null)}
            onJoin={onJoin}
            onJoined={onJoined}
            onOpenWallet={() => {
              setJoinTargetId(null);
              onOpenWallet();
            }}
          />
        ) : (
          <Sheet title="Арена недоступна" onClose={() => setJoinTargetId(null)}>
            <p className="sheet-text">
              Эта арена уже заполнена или завершена. Выберите другую арену или создайте свою,
              когда все открытые будут заполнены.
            </p>
            <button
              type="button"
              className="btn btn-secondary btn-block"
              onClick={() => setJoinTargetId(null)}
            >
              Понятно
            </button>
          </Sheet>
        ))}
    </>
  );
}
