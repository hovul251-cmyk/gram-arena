import type { Currency, DisplayRates } from './types';

export const CURRENCIES: { id: Currency; label: string }[] = [
  { id: 'USDT', label: 'USDT' },
  { id: 'RUB', label: '₽ Рубли' },
  { id: 'STARS', label: '★ Stars' },
];

const rubFormatter = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });
const rubRateFormatter = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });

/** Переводит строку/число USDT в число; некорректные значения превращаются в 0. */
export function usdtNumber(value: string | number): number {
  const parsed = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

/** USDT → целые центы (1 USDT = 100 центов). */
export function toCents(value: string | number): number {
  return Math.round(usdtNumber(value) * 100);
}

export function centsToUsdt(cents: number): string {
  return (cents / 100).toFixed(2);
}

/** Компактная запись центов для поля ввода: 100 → «1», 250 → «2.5», 255 → «2.55». */
export function centsToInput(cents: number): string {
  const usdt = (cents / 100).toFixed(2);
  return usdt.replace(/\.00$/, '').replace(/(\.\d)0$/, '$1');
}

/**
 * Разбирает введённую сумму в центы. Возвращает null, если формат неверный
 * или сумма не положительная. Допускаются точка и запятая, не более 2 знаков.
 */
export function parseCents(input: string): number | null {
  const normalized = input.trim().replace(',', '.');
  if (!/^\d{1,7}(\.\d{1,2})?$/.test(normalized)) return null;
  const value = Number(normalized);
  if (!Number.isFinite(value) || value <= 0) return null;
  return Math.round(value * 100);
}

export function formatMoney(
  usdt: string | number,
  currency: Currency,
  rates: DisplayRates,
): string {
  const value = usdtNumber(usdt);
  if (currency === 'RUB') return `${rubFormatter.format(value * rates.RUB)} ₽`;
  if (currency === 'STARS') return `${rubFormatter.format(Math.round(value * rates.STARS))} ⭐`;
  return `${value.toFixed(2)} USDT`;
}

export function formatRate(rate: number): string {
  return rubRateFormatter.format(rate);
}

/** Знаковая сумма операции в USDT: «+3.00 USDT», «−2.00 USDT». */
export function signedUsdt(value: string): string {
  const amount = usdtNumber(value);
  const sign = amount > 0 ? '+' : amount < 0 ? '−' : '';
  return `${sign}${Math.abs(amount).toFixed(2)} USDT`;
}

/** Знаковая сумма операции в выбранной валюте отображения. */
export function signedMoney(value: string, currency: Currency, rates: DisplayRates): string {
  const amount = usdtNumber(value);
  const sign = amount > 0 ? '+' : amount < 0 ? '−' : '';
  return `${sign}${formatMoney(Math.abs(amount), currency, rates)}`;
}

/** Набор быстрых ставок от минимальной до максимальной (в центах). */
export function stakePresets(minCents: number, maxCents: number, multiplier = 10): number[] {
  const candidates = [
    minCents,
    minCents * 2,
    minCents * 3,
    minCents * 5,
    minCents * multiplier,
    maxCents,
  ];
  const seen = new Set<number>();
  const result: number[] = [];
  for (const candidate of candidates) {
    if (candidate >= minCents && candidate <= maxCents && !seen.has(candidate)) {
      seen.add(candidate);
      result.push(candidate);
    }
  }
  return result.sort((a, b) => a - b);
}

export function formatDateTime(iso: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

export function formatShortDate(iso: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short' }).format(date);
}
