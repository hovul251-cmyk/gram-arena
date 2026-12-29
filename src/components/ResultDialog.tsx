import { useEffect } from 'react';
import { Swords, Trophy } from 'lucide-react';
import type { JoinArenaResponse } from '../types';

type ResultDialogProps = {
  result: JoinArenaResponse;
  onClose: () => void;
};

/** Итог розыгрыша арены: показывается тому, кто занял последнее место. */
export function ResultDialog({ result, onClose }: ResultDialogProps) {
  const { arena, you_won } = result;
  const winner = arena.winner;
  const me = arena.participants.find((participant) => participant.is_me);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  return (
    <div className="dialog-backdrop" onClick={onClose}>
      <div
        className="dialog-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="result-title"
        onClick={(event) => event.stopPropagation()}
      >
        <div
          className={`dialog-icon ${you_won ? 'dialog-icon-win' : 'dialog-icon-lose'}`}
          aria-hidden="true"
        >
          {you_won ? <Trophy size={28} /> : <Swords size={28} />}
        </div>

        <h2 id="result-title">{you_won ? 'Победа!' : 'В этот раз не повезло'}</h2>

        {you_won ? (
          <>
            <p className="dialog-text">
              Вы забрали банк арены «{arena.title}» со ставкой {me?.stake ?? winner?.stake ?? '0.00'} USDT.
            </p>
            <div className="dialog-amount positive">+{arena.prize_pool} USDT</div>
            <p className="dialog-sub">зачислено на баланс</p>
          </>
        ) : (
          <>
            <p className="dialog-text">
              Банк арены «{arena.title}» забрал <b>{winner?.name ?? 'другой игрок'}</b>
              {winner ? ` со ставкой ${winner.stake} USDT` : ''}.
            </p>
            <div className="dialog-amount">{arena.prize_pool} USDT</div>
            <p className="dialog-sub">
              размер банка · ваша ставка {me?.stake ?? '0.00'} USDT
            </p>
          </>
        )}

        <ul className="dialog-chances">
          {arena.participants.map((participant, index) => (
            <li key={`${participant.name}-${index}`} className={participant.is_me ? 'is-me' : ''}>
              <span>{participant.is_me ? 'Вы' : participant.name}</span>
              <b>
                {participant.stake} USDT · {participant.chance.toFixed(1)}%
              </b>
            </li>
          ))}
        </ul>

        <p className="dialog-sub">Баланс: {result.balance} USDT</p>

        <button type="button" className="btn btn-primary btn-block" onClick={onClose}>
          {you_won ? 'Забрать' : 'Понятно'}
        </button>
      </div>
    </div>
  );
}
