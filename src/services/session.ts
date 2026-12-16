import { BACKEND_URL } from './backendConfig';

/**
 * Пропуск (токен сессии): сервер выдаёт его при входе, интерфейс хранит в браузере
 * и добавляет к каждому запросу. Паролей в браузере нет.
 */
const TOKEN_KEY = 'closet_session_token_v1';

export function getSessionToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setSessionToken(token: string | null): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    // Хранилище недоступно (приватный режим): сессия проживёт до перезагрузки вкладки.
  }
}

export function authHeaders(headers: Record<string, string> = {}): Record<string, string> {
  const token = getSessionToken();
  return token ? { ...headers, Authorization: `Bearer ${token}` } : headers;
}

type ExpiredListener = () => void;
const expiredListeners = new Set<ExpiredListener>();

/** Сервер отозвал или не узнал пропуск — интерфейс должен вернуть человека на экран входа. */
export function onSessionExpired(listener: ExpiredListener): () => void {
  expiredListeners.add(listener);
  return () => { expiredListeners.delete(listener); };
}

/** fetch к серверу с пропуском. Ответ 401 на запрос с пропуском завершает сессию. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getSessionToken();
  const headers = new Headers(init.headers);
  if (token) headers.set('Authorization', `Bearer ${token}`);
  const response = await fetch(`${BACKEND_URL}${path}`, { ...init, headers });
  // Пропуск мог смениться, пока шёл запрос (выход и новый вход): чужую сессию не трогаем.
  if (response.status === 401 && token && getSessionToken() === token) {
    setSessionToken(null);
    expiredListeners.forEach((listener) => listener());
  }
  return response;
}
