import type {
  AppConfig,
  ArenaResponse,
  ArenasResponse,
  AuthResponse,
  CaseOpenResponse,
  CasesResponse,
  ChatMessagesResponse,
  ChatSendResponse,
  CreateArenaPayload,
  CreateArenaResponse,
  DepositResponse,
  GiftCheckResponse,
  GiftIntentResponse,
  GiftState,
  GuestProfile,
  JoinArenaResponse,
  MeResponse,
  AdminWithdrawal,
  Withdrawal,
  WithdrawalResponse,
} from './types';

let apiBaseUrl = '';
let configPromise: Promise<string> | null = null;

/** Читает публичный config.json рядом с сайтом, чтобы адрес API можно было менять без пересборки. */
export function loadRuntimeConfig(force = false): Promise<string> {
  if (configPromise && !force) return configPromise;
  configPromise = (async () => {
    apiBaseUrl = '';
    try {
      const response = await fetch(`${import.meta.env.BASE_URL}config.json`, { cache: 'no-store' });
      if (response.ok) {
        const data = (await response.json()) as { apiBaseUrl?: string };
        if (typeof data.apiBaseUrl === 'string') {
          apiBaseUrl = data.apiBaseUrl.trim().replace(/\/+$/, '');
        }
      }
    } catch {
      // config.json необязателен, если API на том же домене.
    }
    return apiBaseUrl;
  })();
  return configPromise;
}

/** В production без apiBaseUrl в config.json сайт показывает экран «сервер не подключён». */
export function hasApiBaseUrl(): boolean {
  return Boolean(apiBaseUrl) || import.meta.env.DEV;
}

export function errorMessage(error: unknown, fallback = 'Что-то пошло не так. Попробуйте ещё раз.'): string {
  if (error instanceof ApiError) return error.message;
  return fallback;
}

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

type RequestOptions = {
  method?: 'GET' | 'POST' | 'DELETE';
  body?: unknown;
  token?: string | null;
};

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  if (options.token) headers.Authorization = `Bearer ${options.token}`;

  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl}${path}`, {
      method: options.method ?? 'GET',
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(
      'Не удалось связаться с сервером. Проверьте интернет и попробуйте ещё раз.',
      0,
      'network_error',
    );
  }

  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  if (!response.ok) {
    const parsed = data as
      | { error?: { message?: string; code?: string }; detail?: string | unknown[] }
      | null;
    let message = 'Что-то пошло не так. Попробуйте ещё раз.';
    if (parsed?.error?.message) {
      message = parsed.error.message;
    } else if (typeof parsed?.detail === 'string') {
      message = parsed.detail;
    } else if (Array.isArray(parsed?.detail)) {
      message = 'Проверьте введённые данные.';
    } else if (response.status === 502 || response.status === 503 || response.status === 504) {
      message = 'Сервер временно недоступен. Попробуйте чуть позже.';
    }
    const code =
      parsed?.error?.code ?? (response.status === 401 ? 'unauthorized' : 'http_error');
    throw new ApiError(message, response.status, code);
  }

  return data as T;
}

export const api = {
  getConfig: () => request<AppConfig>('/api/config'),

  authGuest: (profile: GuestProfile) =>
    request<AuthResponse>('/api/auth/guest', { method: 'POST', body: profile }),

  authTelegram: (initData: string, token?: string | null) =>
    request<AuthResponse>('/api/auth/telegram', {
      method: 'POST',
      body: { init_data: initData },
      token,
    }),

  getMe: (token: string) => request<MeResponse>('/api/me', { token }),

  requestWithdrawal: (token: string, amount: string, contact: string, requestId: string) =>
    request<WithdrawalResponse>('/api/withdrawals', {
      method: 'POST', token, body: { amount, contact, request_id: requestId },
    }),
  adminWithdrawals: (token: string) =>
    request<{ withdrawals: AdminWithdrawal[]; fees_collected: string }>('/api/admin/withdrawals', { token }),
  resolveWithdrawal: (token: string, id: string, action: 'paid' | 'cancel' | 'retry') =>
    request<Withdrawal>(`/api/admin/withdrawals/${encodeURIComponent(id)}/${action}`, { method: 'POST', token }),

  adminCredit: (token: string, telegramId: string, amount: string, requestId: string) =>
    request<{ balance: string; duplicate: boolean }>('/api/admin/credit', {
      method: 'POST', token,
      body: { telegram_id: telegramId, amount, request_id: requestId },
    }),

  getArenas: (token: string) => request<ArenasResponse>('/api/arenas', { token }),

  getArena: (token: string, arenaId: number) =>
    request<ArenaResponse>(`/api/arenas/${arenaId}`, { token }),

  createArena: (token: string, payload: CreateArenaPayload) =>
    request<CreateArenaResponse>('/api/arenas', { method: 'POST', token, body: payload }),

  joinArena: (token: string, arenaId: number, stake: string) =>
    request<JoinArenaResponse>(`/api/arenas/${arenaId}/join`, {
      method: 'POST',
      token,
      body: { stake },
    }),

  createDeposit: (token: string, amount: string) =>
    request<DepositResponse>('/api/wallet/deposit', {
      method: 'POST',
      token,
      body: { amount },
    }),

  checkDeposit: (token: string, invoiceId: string) =>
    request<DepositResponse>(`/api/wallet/deposit/${encodeURIComponent(invoiceId)}/check`, {
      method: 'POST',
      token,
    }),

  getCases: (token: string) => request<CasesResponse>('/api/cases', { token }),

  openCase: (token: string, caseId: string, requestId: string) =>
    request<CaseOpenResponse>(`/api/cases/${encodeURIComponent(caseId)}/open`, {
      method: 'POST',
      token,
      body: { request_id: requestId },
    }),

  getChatMessages: (token: string, options: { afterId?: number; beforeId?: number; limit?: number } = {}) => {
    const params = new URLSearchParams();
    if (options.afterId) params.set('after_id', String(options.afterId));
    if (options.beforeId) params.set('before_id', String(options.beforeId));
    if (options.limit) params.set('limit', String(options.limit));
    const query = params.toString();
    return request<ChatMessagesResponse>(`/api/chat/messages${query ? `?${query}` : ''}`, { token });
  },

  sendChatMessage: (token: string, text: string) =>
    request<ChatSendResponse>('/api/chat/messages', {
      method: 'POST',
      token,
      body: { text },
    }),

  deleteChatMessage: (token: string, messageId: number) =>
    request<{ ok: boolean }>(`/api/chat/messages/${encodeURIComponent(String(messageId))}`, {
      method: 'DELETE',
      token,
    }),

  getGiftState: (token: string) => request<GiftState>('/api/wallet/gifts', { token }),

  createGiftCode: (token: string) =>
    request<GiftIntentResponse>('/api/wallet/gifts/intent', { method: 'POST', token }),

  checkGift: (token: string) =>
    request<GiftCheckResponse>('/api/wallet/gifts/check', { method: 'POST', token }),
};
