import { Boxes, ShieldCheck, Sparkles } from 'lucide-react';
import valmorovCase from '../assets/valmorov.svg';

/** Раздел кейсов: витрина первого кейса «Вальморов»; открытие появится после настройки призов на сервере. */
export function CasesTab() {
  return (
    <>
      <div className="page-head">
        <div>
          <span className="eyebrow">НАГРАДЫ</span>
          <h2>Кейсы</h2>
        </div>
        <span className="count-badge">1 кейс · скоро</span>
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

      <article className="card case-card">
        <div className="case-art-wrap">
          <img
            className="case-art"
            src={valmorovCase}
            alt="Кейс «Вальморов»: новогодний снежный шар с ёлкой на красной подарочной коробке с золотой надписью «Вальморов», рядом игрушечный поезд, Санта с подарком, леденец и олень"
            loading="lazy"
          />
          <span className="case-status">
            <Sparkles size={12} aria-hidden="true" />
            Скоро
          </span>
        </div>

        <div className="case-body">
          <div className="case-title-row">
            <div>
              <span className="case-kicker">Первый кейс</span>
              <h3>Вальморов</h3>
            </div>
            <span className="case-price">
              <span>Цена</span>
              <b>—</b>
            </span>
          </div>

          <p className="case-desc">
            Из кейса вылетают монеты GRAM, TON и другие токены. Открытие станет доступно, когда
            сервер будет считать призы и шансы — мы не показываем ненастоящие выигрыши.
          </p>

          <button type="button" className="btn btn-primary btn-block" disabled>
            Открытие — скоро
          </button>
        </div>
      </article>

      <div className="fair-line fair-line-card">
        <ShieldCheck size={14} />
        <span>
          Сейчас работают PvP-арены с колесом и пополнение USDT. Кейсы запустим после настройки
          призов на сервере.
        </span>
      </div>
    </>
  );
}
