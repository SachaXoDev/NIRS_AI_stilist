import type { WardrobeItem } from '../types';
import { BACKEND_URL, USE_REAL_BACKEND } from './backendConfig';

/**
 * Гардероб на сервере: снимок вещей синхронизируется полностью, а не по одной вещи.
 * Гости сюда не ходят — их гардероб живёт только в сессии и передаётся в теле запроса чата.
 */
const TIMEOUT_MS = 60_000;

/** Столько вещей сервер принимает в одном снимке (`backend/app/schemas.py`). */
export const MAX_WARDROBE_ITEMS = 500;

function isWardrobeItem(value: unknown): value is WardrobeItem {
  if (!value || typeof value !== 'object') return false;
  return 'id' in value && typeof value.id === 'string' &&
    'title' in value && typeof value.title === 'string' &&
    'category' in value && typeof value.category === 'string';
}

async function readItems(response: Response): Promise<WardrobeItem[] | null> {
  if (!response.ok) return null;
  const body: unknown = await response.json().catch(() => null);
  const items = Array.isArray(body) ? body : body && typeof body === 'object' && 'items' in body ? body.items : null;
  return Array.isArray(items) && items.every(isWardrobeItem) ? items : null;
}

/** Снимок гардероба пользователя на сервере; null — сервер недоступен или ответа нет. */
export async function fetchServerWardrobe(userId: string): Promise<WardrobeItem[] | null> {
  if (!USE_REAL_BACKEND) return null;
  try {
    const response = await fetch(`${BACKEND_URL}/api/wardrobe?user_id=${encodeURIComponent(userId)}`, {
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    return await readItems(response);
  } catch {
    return null;
  }
}

/** Заменить серверный снимок гардероба. false — синхронизация не удалась. */
export async function syncServerWardrobe(userId: string, items: WardrobeItem[]): Promise<boolean> {
  if (!USE_REAL_BACKEND) return false;
  try {
    const response = await fetch(`${BACKEND_URL}/api/wardrobe/sync`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: AbortSignal.timeout(TIMEOUT_MS),
      body: JSON.stringify({ user_id: userId, items }),
    });
    return response.ok;
  } catch {
    return false;
  }
}

/** Базовая капсула бренда с сервера; null — берём локальный JSON. */
export async function fetchBaseCapsule(): Promise<WardrobeItem[] | null> {
  if (!USE_REAL_BACKEND) return null;
  try {
    const response = await fetch(`${BACKEND_URL}/api/wardrobe/base-capsule`, {
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    return await readItems(response);
  } catch {
    return null;
  }
}
