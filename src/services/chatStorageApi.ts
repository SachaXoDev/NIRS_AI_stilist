import type { ChatThread, OutfitLook } from '../types';
import { USE_REAL_BACKEND } from './backendConfig';
import { apiFetch } from './session';

/**
 * Переписка и избранное на сервере — только для вошедшего пользователя.
 * Диалог сохраняется целиком; кто сохранил последним, тот и прав.
 * Везде: null или false — сервер недоступен или отказал, данные остаются в браузере.
 */
const TIMEOUT_MS = 30_000;

async function readList<T>(path: string): Promise<T[] | null> {
  if (!USE_REAL_BACKEND) return null;
  try {
    const response = await apiFetch(path, { signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (!response.ok) return null;
    const body: unknown = await response.json();
    return Array.isArray(body) ? (body as T[]) : null;
  } catch {
    return null;
  }
}

async function send(path: string, method: 'PUT' | 'DELETE', body?: unknown): Promise<boolean> {
  if (!USE_REAL_BACKEND) return false;
  try {
    const response = await apiFetch(path, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    return response.ok;
  } catch {
    return false;
  }
}

export const fetchServerChats = (): Promise<ChatThread[] | null> => readList<ChatThread>('/api/chats');

export const saveServerChat = (thread: ChatThread): Promise<boolean> =>
  send(`/api/chats/${encodeURIComponent(thread.id)}`, 'PUT', thread);

export const deleteServerChat = (id: string): Promise<boolean> =>
  send(`/api/chats/${encodeURIComponent(id)}`, 'DELETE');

export const fetchServerSavedOutfits = (): Promise<OutfitLook[] | null> => readList<OutfitLook>('/api/saved-outfits');

export const saveServerSavedOutfits = (outfits: OutfitLook[]): Promise<boolean> =>
  send('/api/saved-outfits', 'PUT', outfits);
