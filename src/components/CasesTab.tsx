import { Boxes, ShieldCheck } from 'lucide-react';

/** Раздел кейсов: честное пустое состояние, пока кейсы не настроены на сервере. */
export function CasesTab() {
  return (
    <>
      <div className="page-head">
        <div>
          <span className="eyebrow">НАГРАДЫ</span>
          <h2>Кейсы</h2>
        </div>
        <span className="count-badge">0 кейсов</span>
      </div>

      <div className="card info-card">
        <div className="info-icon info-icon-amber" aria-hidden="true">
          <Boxes size={20} />
        </div>
        <div>
          <h3>Случайный приз в USDT</h3>
          <p>
            Открытие кейса спишет указанную стоимость и случайно выберет один из призов.
            Список призов и шансы задаёт сервер.
          </p>
        </div>
      </div>

      <div className="empty-card">
        <div className="empty-icon" aria-hidden="true">
          <Boxes size={24} />
        </div>
        <h3>Кейсы ещё не запущены</h3>
        <p>
          Мы не показываем ненастоящие призы и шансы. Раздел появится, когда кейсы будут
          настроены на сервере.
        </p>
      </div>

      <div className="fair-line fair-line-card">
        <ShieldCheck size={14} />
        <span>Сейчас работают только PvP-арены и пополнение USDT.</span>
      </div>
    </>
  );
}
