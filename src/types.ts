export type Currency = 'USDT' | 'RUB' | 'STARS';

export type DisplayRates = {
  RUB: number;
  STARS: number;
};

export type AppConfig = {
  asset: string;
  payments_enabled: boolean;
  withdrawals_enabled: boolean;
  /** Автовыплата чеком Crypto Pay доступна (вывод включён и настроен Crypto Pay). */
  auto_withdrawals_enabled: boolean;
  min_withdrawal: string;
  /** Комиссия сервиса с пополнения: процент сверх суммы пополнения. */
  deposit_fee_percent: number;
  telegram_auth_enabled: boolean;
  min_deposit: string;
  max_deposit: string;
  min_arena_stake: string;
  max_arena_min_stake: string;
  /** Максимум участников в общей арене (30). */
  max_players: number;
  min_players: number;
  /** Длительность раунда в секундах: новый раунд стартует каждые N секунд. */
  arena_round_seconds: number;
  stake_multiplier: number;
  max_stake: string;
  display_rates: DisplayRates;
};

export type UserProfile = {
  first_name: string;
  last_name: string | null;
  username: string | null;
  photo_url: string | null;
  telegram_linked: boolean;
};

export type AuthResponse = {
  token: string;
  user: UserProfile;
  balance: string;
};

export type Transaction = {
  id: number;
  kind: string;
  amount: string;
  title: string;
  created_at: string;
};

export type WithdrawalStatus = 'pending' | 'paid' | 'cancelled';

export type Withdrawal = {
  id: string;
  amount: string;
  contact: string;
  status: WithdrawalStatus | string;
  /** check — автоматический чек Crypto Pay, manual — выплатил администратор. */
  method: 'check' | 'manual' | string | null;
  check_url: string | null;
  payout_error: string | null;
  created_at: string | null;
  paid_at: string | null;
};

export type WithdrawalResponse = Withdrawal & {
  balance: string;
  duplicate: boolean;
  /** Удалось ли боту отправить чек получателю в Telegram. */
  notified: boolean;
};

export type AdminWithdrawal = Withdrawal & {
  telegram_id: number | null;
  username: string | null;
  first_name: string | null;
};

export type MeResponse = {
  min_withdrawal: string;
  deposit_fee_percent: number;
  is_admin: boolean;
  user: UserProfile;
  balance: string;
  payments_enabled: boolean;
  asset: string;
  transactions: Transaction[];
  withdrawals: Withdrawal[];
};

export type Participant = {
  name: string;
  username: string | null;
  photo_url: string | null;
  stake: string;
  chance: number;
  is_me: boolean;
};

export type Winner = {
  name: string;
  username: string | null;
  photo_url: string | null;
  stake: string;
  is_me: boolean;
  /** Номер сегмента на колесе (порядок участников), null если не найден. */
  index: number | null;
};

export type Arena = {
  id: number;
  title: string;
  status: 'waiting' | 'finished' | 'cancelled';
  min_stake: string;
  max_stake: string;
  max_players: number;
  players_count: number;
  prize_pool: string;
  participants: Participant[];
  winner: Winner | null;
  is_seed: boolean;
  created_by_me: boolean;
  created_at: string;
  /** Ближайшая граница расписания (кратна длительности раунда): время розыгрыша банка. */
  starts_at: string | null;
  finished_at: string | null;
};

export type ArenasResponse = {
  open: Arena[];
  recent: Arena[];
  can_create: boolean;
  stake_multiplier: number;
  server_time: string;
};

export type JoinArenaResponse = {
  arena: Arena;
  balance: string;
};

export type ArenaResponse = {
  arena: Arena;
  balance: string;
  server_time: string;
};

export type CreateArenaResponse = {
  arena: Arena;
  balance: string;
};

export type Invoice = {
  id: string;
  status: string;
  asset: string;
  /** Сумма пополнения (зачисляется на баланс). */
  amount: string;
  /** Комиссия сервиса с этого пополнения. */
  fee: string;
  /** Сколько платить в Crypto Pay: сумма пополнения + комиссия. */
  pay_amount: string;
  pay_url: string | null;
  bot_invoice_url: string | null;
  mini_app_invoice_url: string | null;
  web_app_invoice_url: string | null;
  credited: boolean;
  created_at: string;
  paid_at: string | null;
};

export type DepositResponse = {
  invoice: Invoice;
  balance: string;
};

export type GuestProfile = {
  first_name?: string | null;
  last_name?: string | null;
  username?: string | null;
  photo_url?: string | null;
};

export type CreateArenaPayload = {
  title?: string;
  min_stake: string;
  max_players: number;
  stake: string;
};
