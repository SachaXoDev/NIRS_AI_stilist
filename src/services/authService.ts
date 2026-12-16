import type { UserAccount, UserRole } from '../types';
import { BACKEND_URL, USE_REAL_BACKEND } from './backendConfig';
import { apiFetch, getSessionToken, setSessionToken } from './session';

/**
 * Вход и регистрация идут через сервер (`/api/auth/*`): он хранит аккаунты и выдаёт пропуск.
 * Без сервера (VITE_USE_REAL_BACKEND не включён) остаётся автономный режим: аккаунты живут
 * в этом браузере, пароль хранится только в виде хеша.
 */
const CURRENT_USER_KEY = 'closet_current_user_v3';
const LOCAL_USERS_KEY = 'closet_local_users_v4';
const TIMEOUT_MS = 15_000;

export interface AuthResult {
  success: boolean;
  user?: UserAccount;
  error?: string;
}

interface ServerUser {
  id: string;
  name: string;
  email: string;
  role: 'user' | 'admin' | 'guest';
}

export function isGuest(user: UserAccount | null | undefined): boolean {
  return Boolean(user?.id.startsWith('guest-'));
}

function toAccount(user: ServerUser): UserAccount {
  if (user.role === 'guest') return guestAccount(user.id);
  return {
    id: user.id,
    name: user.name,
    email: user.email,
    role: user.role,
    vipStatus: user.role === 'admin' ? 'Куратор' : 'Клиент',
    createdAt: '',
  };
}

function guestAccount(id: string): UserAccount {
  return { id, name: 'Гость', email: '', role: 'user', vipStatus: 'Гостевой режим', createdAt: 'Только что' };
}

export function getCurrentUser(): UserAccount | null {
  try {
    const raw = localStorage.getItem(CURRENT_USER_KEY);
    if (!raw) return null;
    const user = JSON.parse(raw) as UserAccount;
    // С сервером войти можно только по пропуску: запись без него осталась от старой версии.
    if (USE_REAL_BACKEND && !getSessionToken()) return null;
    return user;
  } catch (e) {
    console.error('Failed to read current user', e);
    return null;
  }
}

export function setCurrentUser(user: UserAccount | null): void {
  if (user) localStorage.setItem(CURRENT_USER_KEY, JSON.stringify(user));
  else localStorage.removeItem(CURRENT_USER_KEY);
}

async function errorText(response: Response, fallback: string): Promise<string> {
  const body: unknown = await response.json().catch(() => null);
  const detail = body && typeof body === 'object' && 'detail' in body ? body.detail : null;
  return typeof detail === 'string' ? detail : fallback;
}

async function openSession(path: string, body: unknown, fallback: string): Promise<AuthResult> {
  try {
    const response = await apiFetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    if (!response.ok) return { success: false, error: await errorText(response, fallback) };
    const session = (await response.json()) as { token: string; user: ServerUser };
    const user = toAccount(session.user);
    setSessionToken(session.token);
    setCurrentUser(user);
    return { success: true, user };
  } catch {
    return { success: false, error: 'Сервер недоступен. Проверьте соединение и попробуйте ещё раз.' };
  }
}

export async function loginUser(email: string, password: string): Promise<AuthResult> {
  if (!password.trim()) return { success: false, error: 'Пожалуйста, введите пароль' };
  if (!USE_REAL_BACKEND) return localLogin(email, password);
  return openSession('/api/auth/login', { email, password }, 'Не удалось войти.');
}

export async function registerUser(name: string, email: string, password: string): Promise<AuthResult> {
  if (password.length < 6) return { success: false, error: 'Пароль должен быть не короче 6 символов' };
  if (!USE_REAL_BACKEND) return localRegister(name, email, password);
  const guestToken = getSessionToken();
  const result = await openSession('/api/auth/register', { name, email, password }, 'Не удалось зарегистрироваться.');
  // Гость зарегистрировался: его гостевой пропуск больше не нужен, сервер сотрёт временные данные.
  // Отзываем только после успеха, иначе при ошибке регистрации гость остался бы без пропуска.
  if (result.success && guestToken) void revoke(guestToken);
  return result;
}

/** Отозвать пропуск на сервере. Сбой сети не мешает: в браузере пропуска уже нет. */
async function revoke(token: string): Promise<void> {
  try {
    await fetch(`${BACKEND_URL}/api/auth/logout`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    // Пропуск истечёт сам.
  }
}

/** Гость: сервер выдаёт случайный номер и пропуск. Без сервера гость живёт только в браузере. */
export async function startGuestSession(): Promise<UserAccount> {
  if (USE_REAL_BACKEND) {
    const result = await openSession('/api/auth/guest', undefined, 'Не удалось открыть гостевой режим.');
    if (result.user) return result.user;
  }
  const user = guestAccount(`guest-${crypto.randomUUID()}`);
  setCurrentUser(user);
  return user;
}

export async function logoutUser(): Promise<void> {
  // Сначала забываем пропуск в браузере: если человек сразу войдёт снова, поздний ответ
  // сервера на выход не должен стереть уже новый пропуск.
  const token = getSessionToken();
  setSessionToken(null);
  setCurrentUser(null);
  if (USE_REAL_BACKEND && token) await revoke(token);
}

/**
 * Проверить сохранённый пропуск при открытии страницы.
 * `null` — пропуск больше не действует; `undefined` — сервер не ответил, оставляем как есть.
 */
export async function restoreSession(): Promise<UserAccount | null | undefined> {
  if (!USE_REAL_BACKEND) return undefined;
  if (!getSessionToken()) return null;
  try {
    const response = await apiFetch('/api/auth/me', { signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (response.status === 401) return null;
    if (!response.ok) return undefined;
    const user = toAccount(((await response.json()) as { user: ServerUser }).user);
    setCurrentUser(user);
    return user;
  } catch {
    return undefined;
  }
}

// --- Панель администратора ------------------------------------------------------------------

export async function fetchUsers(): Promise<UserAccount[]> {
  if (!USE_REAL_BACKEND) return readLocalUsers().map(({ user }) => user);
  const response = await apiFetch('/api/auth/users', { signal: AbortSignal.timeout(TIMEOUT_MS) });
  if (!response.ok) throw new Error(await errorText(response, 'Не удалось загрузить список пользователей.'));
  return ((await response.json()) as ServerUser[]).map(toAccount);
}

export async function updateUserRole(userId: string, role: UserRole): Promise<UserAccount> {
  if (!USE_REAL_BACKEND) {
    const users = readLocalUsers().map((entry) => entry.user.id === userId ? { ...entry, user: { ...entry.user, role } } : entry);
    localStorage.setItem(LOCAL_USERS_KEY, JSON.stringify(users));
    const updated = users.find((entry) => entry.user.id === userId);
    if (!updated) throw new Error('Пользователь не найден.');
    return updated.user;
  }
  const response = await apiFetch(`/api/auth/users/${encodeURIComponent(userId)}/role`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ role }),
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(await errorText(response, 'Не удалось изменить роль.'));
  return toAccount((await response.json()) as ServerUser);
}

// --- Автономный режим без сервера ------------------------------------------------------------

interface LocalUser {
  user: UserAccount;
  salt: string;
  passwordHash: string;
}

function readLocalUsers(): LocalUser[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(LOCAL_USERS_KEY) || '[]');
    return Array.isArray(parsed) ? (parsed as LocalUser[]) : [];
  } catch {
    return [];
  }
}

async function digest(salt: string, password: string): Promise<string> {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(`${salt}:${password}`));
  return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

async function localLogin(email: string, password: string): Promise<AuthResult> {
  const normalized = email.trim().toLowerCase();
  const found = readLocalUsers().find((entry) => entry.user.email === normalized);
  if (!found || (await digest(found.salt, password)) !== found.passwordHash) {
    return { success: false, error: 'Неверная почта или пароль.' };
  }
  setCurrentUser(found.user);
  return { success: true, user: found.user };
}

async function localRegister(name: string, email: string, password: string): Promise<AuthResult> {
  const normalized = email.trim().toLowerCase();
  const users = readLocalUsers();
  if (users.some((entry) => entry.user.email === normalized)) {
    return { success: false, error: 'Пользователь с такой почтой уже зарегистрирован' };
  }
  const salt = crypto.randomUUID();
  const user: UserAccount = {
    id: `user-${crypto.randomUUID()}`,
    name: name.trim() || 'Клиент',
    email: normalized,
    role: 'user',
    vipStatus: 'Клиент',
    createdAt: 'Сегодня',
  };
  localStorage.setItem(LOCAL_USERS_KEY, JSON.stringify([{ user, salt, passwordHash: await digest(salt, password) }, ...users]));
  setCurrentUser(user);
  return { success: true, user };
}
