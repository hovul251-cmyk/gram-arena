import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from 'react';
import { ArrowDown, MessageCircle, RefreshCw, Send, ShieldCheck, Trash2 } from 'lucide-react';
import { api, errorMessage } from '../api';
import type { ChatMessage } from '../types';
import { Avatar } from './Avatar';

type ToastKind = 'info' | 'success' | 'error';

type ChatTabProps = {
  token: string;
  onApiFailure: (error: unknown) => void;
  onToast: (text: string, kind?: ToastKind) => void;
};

const PAGE_SIZE = 80;
const POLL_MS = 3000;
// Порог «прилипания» к низу ленты: если пользователь проскроллил выше, не дёргаем его.
const BOTTOM_THRESHOLD = 72;

function prefersReducedMotion(): boolean {
  return (
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

function formatChatTime(value: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const now = new Date();
  const time = date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
  if (date.toDateString() === now.toDateString()) return time;
  const day = date.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' });
  return `${day} ${time}`;
}

function sortById(list: ChatMessage[]): ChatMessage[] {
  return [...list].sort((a, b) => a.id - b.id);
}

function MessageRow({
  message,
  canDelete,
  confirming,
  deleting,
  onAskDelete,
  onDelete,
}: {
  message: ChatMessage;
  canDelete: boolean;
  confirming: boolean;
  deleting: boolean;
  onAskDelete: (id: number | null) => void;
  onDelete: (id: number) => void;
}) {
  const { author } = message;
  return (
    <div className={`chat-msg${message.is_me ? ' is-me' : ''}`}>
      {!message.is_me && <Avatar name={author.name} photoUrl={author.photo_url} size="sm" />}
      <div className="chat-msg-main">
        <div className="chat-msg-meta">
          {message.is_me ? (
            <b>Вы</b>
          ) : (
            <>
              <b>{author.name}</b>
              {author.is_admin && <span className="chat-badge-admin">админ</span>}
              {author.username && <span className="chat-username">@{author.username}</span>}
            </>
          )}
          <time dateTime={message.created_at ?? undefined}>{formatChatTime(message.created_at)}</time>
        </div>
        <div className="chat-bubble">
          <span className="chat-text">{message.text}</span>
          {canDelete &&
            (confirming ? (
              <span className="chat-delete-confirm">
                <button
                  type="button"
                  className="chat-delete-btn is-confirm"
                  onClick={() => onDelete(message.id)}
                  disabled={deleting}
                >
                  {deleting ? 'Удаляем…' : 'Удалить?'}
                </button>
                <button
                  type="button"
                  className="chat-delete-btn"
                  onClick={() => onAskDelete(null)}
                  disabled={deleting}
                >
                  Отмена
                </button>
              </span>
            ) : (
              <button
                type="button"
                className="chat-delete-btn"
                aria-label="Удалить сообщение"
                title="Удалить сообщение (только для администратора)"
                onClick={() => onAskDelete(message.id)}
              >
                <Trash2 size={13} aria-hidden="true" />
              </button>
            ))}
        </div>
      </div>
    </div>
  );
}

/**
 * Общий чат Arena: сообщения хранятся на сервере, лента подтягивает новые
 * опросом, пока вкладка открыта. Свои сообщения отправляются на сервер и
 * добавляются в ленту только после подтверждения (без «фейковых» отправок).
 */
export function ChatTab({ token, onApiFailure, onToast }: ChatTabProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [hasOlder, setHasOlder] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);
  const [maxLength, setMaxLength] = useState(300);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [newBelow, setNewBelow] = useState(false);
  const [stale, setStale] = useState(false);

  const listRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const lastIdRef = useRef(0);
  const atBottomRef = useRef(true);
  const pollBusyRef = useRef(false);
  const loadingOlderRef = useRef(false);
  const sendingRef = useRef(false);

  const scrollToBottom = useCallback((smooth = false) => {
    const el = listRef.current;
    if (!el) return;
    atBottomRef.current = true;
    setNewBelow(false);
    el.scrollTo({
      top: el.scrollHeight,
      behavior: smooth && !prefersReducedMotion() ? 'smooth' : 'auto',
    });
  }, []);

  // Первичная загрузка последних сообщений (и повтор по кнопке).
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setMessages([]);
    setHasOlder(false);
    setNewBelow(false);
    setStale(false);
    setConfirmId(null);
    lastIdRef.current = 0;
    atBottomRef.current = true;

    void api
      .getChatMessages(token, { limit: PAGE_SIZE })
      .then((res) => {
        if (cancelled) return;
        const list = sortById(res.messages);
        setMessages(list);
        setHasOlder(Boolean(res.has_more));
        setIsAdmin(Boolean(res.is_admin));
        setMaxLength(res.max_length || 300);
        lastIdRef.current = list.length > 0 ? list[list.length - 1].id : 0;
        window.requestAnimationFrame(() => {
          window.requestAnimationFrame(() => {
            if (!cancelled) scrollToBottom(false);
          });
        });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        onApiFailure(error);
        setLoadError(errorMessage(error, 'Не удалось загрузить чат. Проверьте интернет.'));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [token, reloadNonce, onApiFailure, scrollToBottom]);

  // Добавляет сообщения в ленту без дублей.
  const appendMessages = useCallback((incoming: ChatMessage[]) => {
    if (incoming.length === 0) return;
    setMessages((prev) => {
      const known = new Set(prev.map((item) => item.id));
      const fresh = incoming.filter((item) => !known.has(item.id));
      if (fresh.length === 0) return prev;
      return sortById([...prev, ...fresh]);
    });
  }, []);

  // Опрос новых сообщений, пока вкладка чата открыта и страница видима.
  useEffect(() => {
    if (loading || loadError) return;

    const tick = async () => {
      if (pollBusyRef.current || document.visibilityState !== 'visible') return;
      pollBusyRef.current = true;
      try {
        const res = await api.getChatMessages(token, {
          afterId: lastIdRef.current || undefined,
          limit: PAGE_SIZE,
        });
        setStale(false);
        setIsAdmin(Boolean(res.is_admin));
        const incoming = res.messages.filter((item) => item.id > lastIdRef.current);
        if (incoming.length > 0) {
          lastIdRef.current = Math.max(lastIdRef.current, incoming[incoming.length - 1].id);
          appendMessages(incoming);
          if (atBottomRef.current) {
            window.requestAnimationFrame(() => scrollToBottom(false));
          } else {
            setNewBelow(true);
          }
        }
      } catch (error) {
        onApiFailure(error);
        setStale(true);
      } finally {
        pollBusyRef.current = false;
      }
    };

    const timer = window.setInterval(() => void tick(), POLL_MS);
    const onVisible = () => {
      if (document.visibilityState === 'visible') void tick();
    };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('focus', onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('focus', onVisible);
    };
  }, [token, loading, loadError, appendMessages, onApiFailure, scrollToBottom]);

  const handleScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < BOTTOM_THRESHOLD;
    atBottomRef.current = nearBottom;
    if (nearBottom && newBelow) setNewBelow(false);
  };

  const loadOlder = async () => {
    if (loadingOlderRef.current || messages.length === 0) return;
    const oldestId = messages[0].id;
    loadingOlderRef.current = true;
    setLoadingOlder(true);
    const el = listRef.current;
    const prevHeight = el?.scrollHeight ?? 0;
    const prevTop = el?.scrollTop ?? 0;
    try {
      const res = await api.getChatMessages(token, { beforeId: oldestId, limit: PAGE_SIZE });
      setHasOlder(Boolean(res.has_more));
      if (res.messages.length > 0) {
        appendMessages(res.messages);
        window.requestAnimationFrame(() => {
          const node = listRef.current;
          if (node) node.scrollTop = node.scrollHeight - prevHeight + prevTop;
        });
      }
    } catch (error) {
      onApiFailure(error);
      onToast(errorMessage(error, 'Не удалось загрузить более ранние сообщения.'), 'error');
    } finally {
      loadingOlderRef.current = false;
      setLoadingOlder(false);
    }
  };

  const send = async () => {
    if (sendingRef.current) return;
    const text = draft.trim();
    if (!text) {
      setSendError('Введите сообщение.');
      return;
    }
    if (text.length > maxLength) {
      setSendError(`Сообщение длиннее ${maxLength} символов.`);
      return;
    }
    sendingRef.current = true;
    setSending(true);
    setSendError(null);
    try {
      const res = await api.sendChatMessage(token, draft);
      const message = res.message;
      lastIdRef.current = Math.max(lastIdRef.current, message.id);
      appendMessages([message]);
      setDraft('');
      setConfirmId(null);
      if (textareaRef.current) textareaRef.current.style.height = 'auto';
      window.requestAnimationFrame(() => scrollToBottom(true));
    } catch (error) {
      onApiFailure(error);
      setSendError(errorMessage(error, 'Не удалось отправить сообщение. Попробуйте ещё раз.'));
    } finally {
      sendingRef.current = false;
      setSending(false);
      textareaRef.current?.focus();
    }
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    void send();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void send();
    }
  };

  const handleDelete = async (messageId: number) => {
    if (deletingId !== null) return;
    setDeletingId(messageId);
    try {
      await api.deleteChatMessage(token, messageId);
      setMessages((prev) => prev.filter((item) => item.id !== messageId));
      setConfirmId(null);
    } catch (error) {
      onApiFailure(error);
      onToast(errorMessage(error, 'Не удалось удалить сообщение.'), 'error');
    } finally {
      setDeletingId(null);
    }
  };

  const draftLength = draft.length;
  const nearLimit = draftLength > maxLength - 60;
  const canSend = draft.trim().length > 0 && !sending;

  return (
    <>
      <div className="page-head">
        <div>
          <span className="eyebrow">ОБЩЕНИЕ</span>
          <h2>Чат</h2>
        </div>
        <span className="count-badge">общий</span>
      </div>

      <div className="card info-card">
        <div className="info-icon info-icon-amber" aria-hidden="true">
          <MessageCircle size={20} />
        </div>
        <div>
          <h3>Общий чат игроков</h3>
          <p>
            Сообщения видны всем участникам Arena и сохраняются на сервере. Будьте вежливы:
            спам, оскорбления и реклама удаляются администратором.
          </p>
        </div>
      </div>

      <section className="card chat-card" aria-label="Общий чат">
        <div
          className="chat-list"
          ref={listRef}
          onScroll={handleScroll}
          role="log"
          aria-label="Сообщения общего чата"
          aria-live="polite"
          tabIndex={0}
        >
          {loading && messages.length === 0 && (
            <div className="chat-state" role="status">
              <span className="spinner" aria-hidden="true" />
              <p>Загружаем сообщения…</p>
            </div>
          )}

          {!loading && loadError && messages.length === 0 && (
            <div className="chat-state" role="alert">
              <p>{loadError}</p>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setReloadNonce((value) => value + 1)}
              >
                <RefreshCw size={14} aria-hidden="true" />
                Повторить
              </button>
            </div>
          )}

          {!loading && !loadError && messages.length === 0 && (
            <div className="chat-state chat-empty">
              <MessageCircle size={26} aria-hidden="true" />
              <p>Сообщений пока нет. Напишите первым — это увидят все игроки.</p>
            </div>
          )}

          {messages.length > 0 && hasOlder && (
            <button
              type="button"
              className="link-btn chat-older-btn"
              onClick={() => void loadOlder()}
              disabled={loadingOlder}
            >
              {loadingOlder ? 'Загружаем…' : 'Показать более ранние сообщения'}
            </button>
          )}

          {messages.map((message) => (
            <MessageRow
              key={message.id}
              message={message}
              canDelete={isAdmin}
              confirming={confirmId === message.id}
              deleting={deletingId === message.id}
              onAskDelete={setConfirmId}
              onDelete={(id) => void handleDelete(id)}
            />
          ))}
        </div>

        {newBelow && (
          <button
            type="button"
            className="chat-jump-btn"
            onClick={() => scrollToBottom(true)}
          >
            <ArrowDown size={14} aria-hidden="true" />
            Новые сообщения
          </button>
        )}

        <form className="chat-composer" onSubmit={handleSubmit}>
          <textarea
            ref={textareaRef}
            className="chat-input"
            aria-label="Текст сообщения"
            placeholder="Написать сообщение…"
            value={draft}
            rows={1}
            maxLength={maxLength}
            enterKeyHint="send"
            onChange={(event) => {
              setDraft(event.target.value);
              if (sendError) setSendError(null);
              const el = event.currentTarget;
              el.style.height = 'auto';
              el.style.height = `${Math.min(el.scrollHeight, 104)}px`;
            }}
            onKeyDown={handleKeyDown}
            disabled={sending}
          />
          <button
            type="submit"
            className="btn btn-primary chat-send-btn"
            disabled={!canSend}
            aria-label="Отправить сообщение"
          >
            {sending ? (
              <span className="spinner" aria-hidden="true" />
            ) : (
              <Send size={16} aria-hidden="true" />
            )}
            <span>{sending ? 'Отправка…' : 'Отправить'}</span>
          </button>
        </form>

        <div className="chat-composer-meta">
          {sendError ? (
            <span className="form-error" role="alert">
              {sendError}
            </span>
          ) : (
            <span>
              {stale
                ? 'Связь с чатом потеряна — пробуем переподключиться…'
                : 'Enter — отправить, Shift+Enter — новая строка'}
            </span>
          )}
          <span className={nearLimit ? 'chat-counter is-near' : 'chat-counter'}>
            {draftLength > 0 ? `${draftLength}/${maxLength}` : ''}
          </span>
        </div>
      </section>

      <div className="fair-line fair-line-card">
        <ShieldCheck size={14} />
        <span>
          Сообщения привязаны к вашему аккаунту и хранятся на сервере. Отправка ограничена по
          частоте, а администратор может удалять нарушающие правила сообщения.
        </span>
      </div>
    </>
  );
}
