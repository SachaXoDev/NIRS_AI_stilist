import { useState, useEffect, useRef } from 'react';
import { isReplyLanguage } from './types';
import type { WardrobeItem, ChatMessage, ChatThread, UserAccount, OutfitLook, ReplyLanguage, ChatAction } from './types';
import { INITIAL_WARDROBE } from './data/initialWardrobe';
import capsuleExtra from '../rag/data/wardrobe_capsule_extra.json';
import { INITIAL_CHAT_THREADS } from './data/initialChats';
import { askStylist, StylistError } from './services/stylistApi';
import { fetchBaseCapsule, fetchServerWardrobe, MAX_WARDROBE_ITEMS, syncServerWardrobe } from './services/wardrobeApi';
import { getCurrentUser, logoutUser, restoreSession, startGuestSession } from './services/authService';
import { getSessionToken, onSessionExpired } from './services/session';
import {
  deleteServerChat, fetchServerChats, fetchServerSavedOutfits, saveServerChat, saveServerSavedOutfits,
} from './services/chatStorageApi';
import { WardrobeSidebar } from './components/WardrobeSidebar';
import { ChatListSidebar } from './components/ChatListSidebar';
import { ChatArea } from './components/ChatArea';
import { AddItemModal } from './components/AddItemModal';
import { ItemDetailModal } from './components/ItemDetailModal';
import { AuthView } from './components/AuthView';
import { AdminPanel } from './components/AdminPanel';
import { GuestExitModal } from './components/GuestExitModal';
import { SavedOutfitsView } from './components/SavedOutfitsView';
import { ThemeProvider, useTheme } from './context/ThemeContext';
import { Sun, Moon } from 'lucide-react';

const BASE_CAPSULE: WardrobeItem[] = [...INITIAL_WARDROBE, ...(capsuleExtra as WardrobeItem[])];

const WARDROBE_STORAGE_PREFIX = 'closet_wardrobe_user_';
const THREADS_STORAGE_PREFIX = 'closet_threads_user_';
const SAVED_OUTFITS_PREFIX = 'closet_saved_outfits_user_';
// Отметка «переписка и избранное этого аккаунта уже перенесены на сервер». Пока её нет,
// пустой ответ сервера значит «ещё не переносили», и локальные данные уходят на сервер;
// после — сервер главный, даже когда он пуст (диалоги удалены с другого устройства).
const SERVER_DATA_PREFIX = 'closet_server_data_v1_';

function getUserSavedOutfitsKey(userId?: string | null): string {
  return `${SAVED_OUTFITS_PREFIX}${userId || 'anonymous'}`;
}

function loadUserSavedOutfits(user: UserAccount | null): OutfitLook[] {
  if (!user || user.id.startsWith('guest-')) return [];
  const key = getUserSavedOutfitsKey(user.id);
  const saved = localStorage.getItem(key);
  if (saved) {
    try {
      const parsed = JSON.parse(saved);
      if (Array.isArray(parsed)) return parsed;
    } catch (e) {
      console.error('Failed to parse saved outfits', e);
    }
  }
  return [];
}

function getUserWardrobeKey(userId?: string | null): string {
  return `${WARDROBE_STORAGE_PREFIX}${userId || 'anonymous'}`;
}

function getUserThreadsKey(userId?: string | null): string {
  return `${THREADS_STORAGE_PREFIX}${userId || 'anonymous'}`;
}

function loadUserWardrobe(user: UserAccount | null): WardrobeItem[] {
  if (!user) return [];

  // Гость всегда начинает с чистого гардероба (0 вещей)
  if (user.id.startsWith('guest-')) {
    return [];
  }

  // Для Елены (демо-пользователя) даем готовую капсулу
  if (user.email === 'elena@12storeez.com') {
    const key = getUserWardrobeKey(user.id);
    const saved = localStorage.getItem(key);
    if (saved) {
      try {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed)) return parsed;
      } catch (e) {
        console.error('Failed to parse wardrobe', e);
      }
    }
    return BASE_CAPSULE;
  }

  const key = getUserWardrobeKey(user.id);
  const saved = localStorage.getItem(key);
  if (saved) {
    try {
      const parsed = JSON.parse(saved);
      if (Array.isArray(parsed)) return parsed;
    } catch (e) {
      console.error('Failed to parse wardrobe', e);
    }
  }

  return [];
}

function createDefaultThreadForUser(userName?: string): ChatThread {
  const greeting = userName && userName !== 'Гость' ? `Здравствуйте, ${userName}.` : 'Здравствуйте.';
  return {
    id: `thread-${Date.now()}`,
    title: 'Консультация стилиста',
    autoTitlePending: true,
    createdAt: 'Только что',
    updatedAt: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    messages: [
      {
        id: `welcome-${Date.now()}`,
        sender: 'assistant',
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        text: `${greeting} Рад приветствовать вас в 12 STOREEZ AI Lookbook. Опишите повод, погоду или выберите вещь из вашей коллекции — и я соберу законченный образ.`,
      },
    ],
  };
}

function loadUserThreads(user: UserAccount | null): ChatThread[] {
  if (!user) return [];
  const key = getUserThreadsKey(user.id);
  const saved = localStorage.getItem(key);
  if (saved) {
    try {
      const parsed = JSON.parse(saved);
      if (Array.isArray(parsed) && parsed.length > 0) return parsed;
    } catch (e) {
      console.error('Failed to parse chat threads', e);
    }
  }

  // Для Елены (демо-пользователя) даем готовые демонстрационные диалоги
  if (user.email === 'elena@12storeez.com') {
    return INITIAL_CHAT_THREADS;
  }

  // Для новых зарегистрированных пользователей или гостей создаем их персональный чистый диалог
  return [createDefaultThreadForUser(user.name)];
}

export type MainScreen = 'atelier' | 'admin' | 'auth';
export type AtelierTab = 'chat' | 'wardrobe' | 'saved';

function HeaderContent({
  currentScreen,
  atelierTab,
  onAtelierTabChange,
  wardrobeCount,
  savedCount,
  currentUser,
  onLogout,
}: {
  currentScreen: MainScreen;
  atelierTab: AtelierTab;
  onAtelierTabChange: (tab: AtelierTab) => void;
  wardrobeCount: number;
  savedCount: number;
  currentUser: UserAccount | null;
  onLogout: () => void;
}) {
  const { theme, toggleTheme } = useTheme();

  return (
    <header className="h-14 sm:h-16 border-b border-[#DFD9CF] dark:border-night-divider bg-[#F6F4F0] dark:bg-night-canvas px-4 sm:px-8 flex items-center justify-between shrink-0 z-30 transition-colors relative">
      {/* 12 STOREEZ Brand */}
      <div className="flex items-center gap-3">
        <span className="text-sm sm:text-base tracking-[0.2em] font-medium text-[#1E1B18] dark:text-night-fg uppercase select-none">
          12 STOREEZ
        </span>
        <span className="w-px h-3 bg-[#DFD9CF] dark:bg-night-divider" />
        <span className="text-[10px] tracking-[0.22em] text-[#7C7469] dark:text-night-muted uppercase font-normal">
          {currentScreen === 'admin' ? 'RAG ADMIN' : 'AI LOOKBOOK'}
        </span>
      </div>

      {/* Main Nav: Only in client atelier */}
      {currentScreen === 'atelier' && (
        <nav className="flex items-center gap-6 sm:gap-8">
          <button
            onClick={() => onAtelierTabChange('chat')}
            className={`text-xs uppercase tracking-[0.16em] py-2 transition-colors relative font-normal cursor-pointer ${
              atelierTab === 'chat'
                ? 'text-[#1E1B18] dark:text-night-fg font-medium after:absolute after:bottom-0 after:left-0 after:right-0 after:h-0.5 after:bg-[#1E1B18] dark:after:bg-night-accent'
                : 'text-[#7C7469] dark:text-night-muted hover:text-[#1E1B18] dark:hover:text-night-fg'
            }`}
          >
            Стилист
          </button>

          <button
            onClick={() => onAtelierTabChange('wardrobe')}
            className={`text-xs uppercase tracking-[0.16em] py-2 transition-colors relative font-normal cursor-pointer ${
              atelierTab === 'wardrobe'
                ? 'text-[#1E1B18] dark:text-night-fg font-medium after:absolute after:bottom-0 after:left-0 after:right-0 after:h-0.5 after:bg-[#1E1B18] dark:after:bg-night-accent'
                : 'text-[#7C7469] dark:text-night-muted hover:text-[#1E1B18] dark:hover:text-night-fg'
            }`}
          >
            Гардероб ({wardrobeCount})
          </button>

          <button
            onClick={() => onAtelierTabChange('saved')}
            className={`text-xs uppercase tracking-[0.16em] py-2 transition-colors relative font-normal cursor-pointer ${
              atelierTab === 'saved'
                ? 'text-[#1E1B18] dark:text-night-fg font-medium after:absolute after:bottom-0 after:left-0 after:right-0 after:h-0.5 after:bg-[#1E1B18] dark:after:bg-night-accent'
                : 'text-[#7C7469] dark:text-night-muted hover:text-[#1E1B18] dark:hover:text-night-fg'
            }`}
          >
            Лукбук ({savedCount})
          </button>
        </nav>
      )}

      {currentScreen === 'admin' && (
        <div className="absolute left-1/2 -translate-x-1/2 text-xs uppercase tracking-[0.2em] text-[#7C7469] dark:text-night-muted font-medium pointer-events-none">
          Панель куратора RAG
        </div>
      )}

      {currentScreen === 'auth' && (
        <div className="absolute left-1/2 -translate-x-1/2 text-xs uppercase tracking-[0.22em] text-[#7C7469] dark:text-night-muted font-normal pointer-events-none">
          Авторизация
        </div>
      )}

      {/* Right Controls: Theme Toggle & Logout */}
      <div className="flex items-center gap-3">
        {/* Theme Toggle */}
        <button
          onClick={toggleTheme}
          title="Сменить тему"
          className="p-1.5 text-[#7C7469] hover:text-[#1E1B18] dark:text-night-muted dark:hover:text-night-fg transition-colors cursor-pointer"
        >
          {theme === 'light' ? <Moon className="w-4 h-4" /> : <Sun className="w-4 h-4" />}
        </button>

        {/* User Info & Simple Clean Logout Button */}
        {currentUser && (
          <div className="flex items-center gap-2.5 pl-2 border-l border-[#DFD9CF] dark:border-night-outline">
            <div className="hidden md:flex flex-col items-end">
              <span className="text-xs font-medium text-[#1E1B18] dark:text-night-fg max-w-[130px] truncate leading-tight">
                {currentUser.name}
              </span>
              <span className="text-[10px] text-[#7C7469] dark:text-night-muted leading-tight">
                {currentUser.role === 'admin' ? 'Администратор' : 'Клиент'}
              </span>
            </div>

            {/* Строгая монограмма по первой букве имени для ВСЕХ пользователей */}
            <div className="w-7 h-7 rounded-full bg-[#E5DFD5] dark:bg-night-hover border border-[#DFD9CF] dark:border-night-outline flex items-center justify-center text-[11px] font-medium text-[#1E1B18] dark:text-night-fg select-none">
              {currentUser.name.trim().slice(0, 1).toUpperCase()}
            </div>

            <button
              onClick={onLogout}
              title="Завершить сессию"
              className="px-2.5 py-1 text-[11px] uppercase tracking-[0.12em] text-[#7C7469] dark:text-night-muted hover:text-[#1E1B18] dark:hover:text-night-fg transition-colors cursor-pointer"
            >
              Выйти
            </button>
          </div>
        )}
      </div>
    </header>
  );
}

function MainApp() {
  const [currentUser, setCurrentUser] = useState<UserAccount | null>(() => getCurrentUser());
  const [currentScreen, setCurrentScreen] = useState<MainScreen>(() => {
    const user = getCurrentUser();
    if (!user) return 'auth';
    return user.role === 'admin' ? 'admin' : 'atelier';
  });
  const [atelierTab, setAtelierTab] = useState<AtelierTab>('chat');

  const [wardrobe, setWardrobe] = useState<WardrobeItem[]>(() => {
    return loadUserWardrobe(currentUser);
  });

  const [threads, setThreads] = useState<ChatThread[]>(() => {
    return loadUserThreads(currentUser);
  });

  const [savedOutfits, setSavedOutfits] = useState<OutfitLook[]>(() => {
    return loadUserSavedOutfits(currentUser);
  });

  const [activeThreadId, setActiveThreadId] = useState<string>(() => {
    return threads[0]?.id || 'thread-active';
  });

  // При смене пользователя (логин/логаут/регистрация) загружаем именно его персональные данные
  const serverSyncReady = useRef(false);
  // Что уже лежит на сервере: по диалогу — его JSON, для избранного — JSON всего списка.
  // null — сервер ещё не ответил: отправлять свою копию нельзя, она могла бы затереть серверную.
  const chatsBaseline = useRef<Map<string, string> | null>(null);
  const savedBaseline = useRef<string | null>(null);
  const [syncEpoch, setSyncEpoch] = useState(0);
  useEffect(() => {
    if (!currentUser) return;
    const userWardrobe = loadUserWardrobe(currentUser);
    setWardrobe(userWardrobe);

    const userThreads = loadUserThreads(currentUser);
    setThreads(userThreads);
    setActiveThreadId(userThreads[0]?.id || 'thread-active');

    const userSaved = loadUserSavedOutfits(currentUser);
    setSavedOutfits(userSaved);

    // Пока снимок с сервера не пришёл, отправлять свой нельзя: пустой локальный гардероб
    // стёр бы серверный. Гость на сервере не хранится — он живёт только в сессии.
    const userId = currentUser.id;
    serverSyncReady.current = false;
    chatsBaseline.current = null;
    savedBaseline.current = null;
    if (userId.startsWith('guest-')) {
      serverSyncReady.current = true;
      return;
    }
    let cancelled = false;
    void (async () => {
      const [serverWardrobe, serverChats, serverSaved] = await Promise.all([
        fetchServerWardrobe(), fetchServerChats(), fetchServerSavedOutfits(),
      ]);
      if (cancelled) return;
      // Переписка и избранное: сервер главный, как только на нём что-то есть или перенос уже был.
      // null — сервер недоступен: работаем с копией из браузера и ничего не отправляем.
      const migrated = localStorage.getItem(`${SERVER_DATA_PREFIX}${userId}`) === '1';
      if (serverChats !== null) {
        if (serverChats.length > 0 || migrated) {
          const next = serverChats.length > 0 ? serverChats : [createDefaultThreadForUser(currentUser.name)];
          setThreads(next);
          setActiveThreadId(next[0].id);
        }
        chatsBaseline.current = new Map(serverChats.map((thread) => [thread.id, JSON.stringify(thread)]));
      }
      if (serverSaved !== null) {
        if (serverSaved.length > 0 || migrated) setSavedOutfits(serverSaved);
        savedBaseline.current = JSON.stringify(serverSaved);
      }
      if (serverChats?.length || serverSaved?.length) localStorage.setItem(`${SERVER_DATA_PREFIX}${userId}`, '1');
      setSyncEpoch((epoch) => epoch + 1);
      // null — сервер недоступен: остаёмся на локальном снимке, он уйдёт при следующей правке.
      if (serverWardrobe !== null) {
        // Сервер отвечает за совпадающие id, а вещи, которые есть только в этом браузере,
        // не теряются: иначе правки без сети или со второго устройства пропадали бы молча.
        const known = new Set(serverWardrobe.map((item) => item.id));
        const merged = [...serverWardrobe, ...userWardrobe.filter((item) => !known.has(item.id))];
        setWardrobe(merged);
        if (merged.length !== serverWardrobe.length) void syncServerWardrobe(merged);
      }
      serverSyncReady.current = true;
    })();
    return () => { cancelled = true; };
  }, [currentUser]);

  const requestsRef = useRef(new Map<string, AbortController>());
  const languageRevisions = useRef(new Map<string, number>());
  const [drafts, setDrafts] = useState<Partial<Record<string, ChatMessage>>>({});

  useEffect(() => {
    const requests = requestsRef.current;
    return () => {
      requests.forEach((controller) => controller.abort());
      requests.clear();
    };
  }, []);
  const [isAddModalOpen, setIsAddModalOpen] = useState(false);
  const [selectedItem, setSelectedItem] = useState<WardrobeItem | null>(null);
  const [isGuestExitModalOpen, setIsGuestExitModalOpen] = useState(false);

  const [mobileViewingList, setMobileViewingList] = useState(false);

  // Сохраняем гардероб в ключ пользователя (кроме гостя — гость живет только в памяти сессии)
  useEffect(() => {
    if (currentUser && !currentUser.id.startsWith('guest-')) {
      const key = getUserWardrobeKey(currentUser.id);
      localStorage.setItem(key, JSON.stringify(wardrobe));
    }
  }, [wardrobe, currentUser]);

  // Тот же снимок уходит на сервер: поиск и карточки работают по нему. Правки идут пачкой.
  useEffect(() => {
    if (!currentUser || currentUser.id.startsWith('guest-') || !serverSyncReady.current) return;
    const timer = setTimeout(() => { void syncServerWardrobe(wardrobe); }, 800);
    return () => clearTimeout(timer);
  }, [wardrobe, currentUser]);

  // Переписка и избранное уходят на сервер: изменённые диалоги — целиком, удалённые — удаляются.
  const latest = useRef({ threads, savedOutfits });
  useEffect(() => { latest.current = { threads, savedOutfits }; }, [threads, savedOutfits]);
  const pushToServer = useRef(async (): Promise<void> => undefined);
  useEffect(() => {
    pushToServer.current = async () => {
      const token = getSessionToken();
      const chats = chatsBaseline.current;
      if (!currentUser || currentUser.id.startsWith('guest-') || !token) return;
      // Пропуск сменился (выход, другой аккаунт) — прекращаем: чужое в новый аккаунт не пишем.
      const sameSession = () => getSessionToken() === token;
      let complete = chats !== null && savedBaseline.current !== null;
      if (chats) {
        // Сервер отдаёт сначала сохранённые последними, поэтому верхний диалог сохраняем последним.
        for (const thread of [...latest.current.threads].reverse()) {
          const encoded = JSON.stringify(thread);
          if (chats.get(thread.id) === encoded) continue;
          if (!sameSession()) return;
          if (await saveServerChat(thread)) chats.set(thread.id, encoded);
          else complete = false;
        }
        const kept = new Set(latest.current.threads.map((thread) => thread.id));
        for (const id of [...chats.keys()].filter((known) => !kept.has(known))) {
          if (!sameSession()) return;
          if (await deleteServerChat(id)) chats.delete(id);
          else complete = false;
        }
      }
      if (savedBaseline.current !== null) {
        const encoded = JSON.stringify(latest.current.savedOutfits);
        if (savedBaseline.current !== encoded) {
          if (!sameSession()) return;
          if (await saveServerSavedOutfits(latest.current.savedOutfits)) savedBaseline.current = encoded;
          else complete = false;
        }
      }
      if (complete && sameSession()) localStorage.setItem(`${SERVER_DATA_PREFIX}${currentUser.id}`, '1');
    };
  }, [currentUser]);
  useEffect(() => {
    const timer = setTimeout(() => { void pushToServer.current(); }, 400);
    return () => clearTimeout(timer);
  }, [threads, savedOutfits, currentUser, syncEpoch]);

  // Сохраняем диалоги в ключ пользователя (кроме гостя — гость живет только в памяти сессии)
  useEffect(() => {
    if (currentUser && !currentUser.id.startsWith('guest-')) {
      const key = getUserThreadsKey(currentUser.id);
      localStorage.setItem(key, JSON.stringify(threads));
    }
  }, [threads, currentUser]);

  // Сохраняем избранные образы в ключ пользователя
  useEffect(() => {
    if (currentUser && !currentUser.id.startsWith('guest-')) {
      const key = getUserSavedOutfitsKey(currentUser.id);
      localStorage.setItem(key, JSON.stringify(savedOutfits));
    }
  }, [savedOutfits, currentUser]);

  const handleToggleSaveOutfit = (outfit: OutfitLook) => {
    setSavedOutfits((prev) => {
      const exists = prev.some((o) => o.id === outfit.id);
      if (exists) {
        return prev.filter((o) => o.id !== outfit.id);
      }
      return [outfit, ...prev];
    });
  };

  const handleRemoveSavedOutfit = (outfitId: string) => {
    setSavedOutfits((prev) => prev.filter((o) => o.id !== outfitId));
  };

  const handleRestoreDefaultCapsule = async () => {
    // Капсула бренда приходит с сервера; локальный JSON остаётся запасным вариантом без бэкенда.
    const capsule = (await fetchBaseCapsule()) ?? BASE_CAPSULE;
    setWardrobe((current) => {
      const existing = new Set(current.map((item) => item.id));
      const additions = capsule.filter((item) => !existing.has(item.id));
      return additions.length ? [...current, ...additions] : current;
    });
  };

  const activeThread = threads.find((t) => t.id === activeThreadId) || threads[0];

  const handleCreateNewThread = () => {
    const newId = `thread-${Date.now()}`;
    const newThread: ChatThread = {
      id: newId,
      title: 'Новый диалог',
      autoTitlePending: true,
      createdAt: 'Только что',
      updatedAt: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      messages: [
        {
          id: `welcome-${Date.now()}`,
          sender: 'assistant',
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
          text: 'Здравствуйте. Расскажите о ваших пожеланиях: для какого повода или погоды собираем образ?',
        },
      ],
    };

    setThreads((prev) => [newThread, ...prev]);
    setActiveThreadId(newId);
    setCurrentScreen('atelier');
    setAtelierTab('chat');
    setMobileViewingList(false);
  };

  const handleDeleteThread = (threadId: string) => {
    requestsRef.current.get(threadId)?.abort();
    requestsRef.current.delete(threadId);
    languageRevisions.current.delete(threadId);
    clearDraft(threadId);
    setThreads((prev) => {
      const remaining = prev.filter((t) => t.id !== threadId);
      if (activeThreadId === threadId && remaining.length > 0) {
        setActiveThreadId(remaining[0].id);
      }
      return remaining;
    });
  };

  const handleRenameThread = (threadId: string, newTitle: string) => {
    setThreads((prev) =>
      prev.map((t) => (t.id === threadId ? { ...t, title: newTitle, autoTitlePending: false } : t))
    );
  };

  const handleSelectThread = (threadId: string) => {
    setActiveThreadId(threadId);
    setMobileViewingList(false);
  };

  const handleReplyLanguageChange = (replyLanguage: ReplyLanguage | undefined) => {
    if (!activeThread) return;
    const { id } = activeThread;
    const revisions = languageRevisions.current;
    revisions.set(id, (revisions.get(id) ?? 0) + 1);
    setThreads((prev) => prev.map((thread) => thread.id === id ? { ...thread, replyLanguage } : thread));
  };

  const clearDraft = (threadId: string) => {
    setDrafts((prev) => {
      const next = { ...prev };
      delete next[threadId];
      return next;
    });
  };

  const cancelRequests = () => {
    const requests = requestsRef.current;
    requests.forEach((controller) => controller.abort());
    requests.clear();
    languageRevisions.current.clear();
    setDrafts({});
  };

  const requestReply = async (
    thread: ChatThread,
    turn: ChatMessage,
    context?: { occasion?: string; weather?: string; vibe?: string },
    queryImage?: string,
  ) => {
    const { id: threadId, messages: history, replyLanguage } = thread;
    const languageRevision = languageRevisions.current.get(threadId);
    const requests = requestsRef.current;
    const controller = new AbortController();
    requests.set(threadId, controller);
    const draft: ChatMessage = {
      id: `ai-${crypto.randomUUID()}`,
      sender: 'assistant',
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      text: '',
    };
    setDrafts((prev) => ({ ...prev, [threadId]: draft }));

    const updateDraft = (patch: Pick<ChatMessage, 'text'> | Pick<ChatMessage, 'loadingStage'>) => {
      if (controller.signal.aborted || requests.get(threadId) !== controller) return;
      setDrafts((prev) => {
        const current = prev[threadId];
        return current?.id === draft.id ? { ...prev, [threadId]: { ...current, ...patch } } : prev;
      });
    };

    const commitReply = (message: ChatMessage, useReplyTitle = false, responseLanguage?: ReplyLanguage) => {
      if (controller.signal.aborted || requests.get(threadId) !== controller) return;
      const applyLanguage = isReplyLanguage(responseLanguage) && languageRevisions.current.get(threadId) === languageRevision;
      const outfitTitle = useReplyTitle ? message.suggestedOutfit?.title.trim() : undefined;
      setThreads((prev) => prev.map((thread) => {
        if (thread.id !== threadId) return thread;
        const autoTitle = useReplyTitle && thread.autoTitlePending;
        return {
          ...thread,
          ...(applyLanguage ? { replyLanguage: responseLanguage } : {}),
          ...(autoTitle ? { title: outfitTitle || 'Совет стилиста', autoTitlePending: !outfitTitle } : {}),
          updatedAt: message.timestamp,
          messages: [...thread.messages, message],
        };
      }));
    };

    try {
      const response = await askStylist(turn.stylistQuery ?? turn.text, wardrobe, context, {
        signal: controller.signal,
        replyLanguage: isReplyLanguage(replyLanguage) ? replyLanguage : undefined,
        chatAction: turn.chatAction,
        queryImage,
        offerToken: turn.offerToken,
        // The demo cannot tell whether a backend turn was advice, an edit, or a checked outfit request.
        requireBackendOnFailure: true,
        history: history.slice(-12).map(({ sender, text, stylistQuery, suggestedOutfit, editedOutfit, outfitAlternative, chatAction, offerToken }) => ({
          sender,
          text: suggestedOutfit
            ? `${text.slice(0, 200)}\nВ образе: ${suggestedOutfit.items.map((item) => item.title).join(', ')}`.slice(0, 500)
            : (stylistQuery ?? text).slice(0, 2000),
          chatAction,
          offerToken,
          hasOutfit: Boolean(suggestedOutfit),
          editedOutfit,
          // По этим ID сервер правит образ точечно («замени обувь»), не угадывая состав по названиям.
          itemIds: suggestedOutfit?.items.map((item) => item.id),
          outfitAlternative,
        })),
        onText: (text) => updateDraft({ text }),
        onStage: (loadingStage) => updateDraft({ loadingStage }),
      });
      commitReply({
        ...draft,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        text: response.text,
        suggestedOutfit: response.suggestedOutfit,
        editedOutfit: Boolean(response.edit),
        referencedItemIds: response.referencedItemIds,
        similarItemIds: queryImage ? response.referencedItemIds : undefined,
        outfitAlternative: response.outfitAlternative,
        canSearchWardrobe: response.canSearchWardrobe,
        diagnostics: {
          source: response.source,
          retriever: response.meta?.retriever ?? undefined,
          // Модель отвечала только при source llm/mock: у rules, none и fallback её не было.
          llmModel: response.source === 'llm' || response.source === 'mock' ? response.meta?.llmModel : undefined,
        },
      }, true, response.replyLanguage);
    } catch (error) {
      if (controller.signal.aborted) return;
      console.error(error);
      // Сервер объяснил причину (лимит длины, поиск недоступен) — показываем её, а не заглушку.
      commitReply({
        ...draft,
        text: error instanceof StylistError
          ? error.message
          : 'Не удалось получить ответ стилиста. Пожалуйста, повторите запрос.',
      });
    } finally {
      if (requests.get(threadId) === controller) {
        requests.delete(threadId);
        clearDraft(threadId);
      }
    }
  };

  const handleSendMessage = (
    text: string,
    action?: { kind: ChatAction; responseId: string },
    context?: { occasion?: string; weather?: string; vibe?: string },
    queryImage?: string,
  ) => {
    if (!activeThread || requestsRef.current.has(activeThread.id)) return;
    const { id: currentId, messages } = activeThread;
    const timeStr = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

    // Сервер принимает не больше 500 вещей в снимке: объясняем это до запроса, а не после 422.
    if (wardrobe.length > MAX_WARDROBE_ITEMS) {
      setThreads((prev) => prev.map((thread) => thread.id === currentId
        ? {
          ...thread,
          updatedAt: timeStr,
          messages: [...thread.messages, {
            id: `limit-${Date.now()}`,
            sender: 'assistant' as const,
            timestamp: timeStr,
            text: `В гардеробе ${wardrobe.length} вещей, а сервер принимает не больше ${MAX_WARDROBE_ITEMS}. Удалите лишние вещи и повторите запрос.`,
          }],
        }
        : thread));
      return;
    }

    let stylistQuery: string | undefined;
    let offerToken: string | undefined;
    if (action) {
      const reply = messages.at(-1);
      const original = messages.at(-2);
      if (reply?.id !== action.responseId || reply.sender !== 'assistant' ||
          reply.suggestedOutfit || original?.sender !== 'user') return;
      if (action.kind === 'search_wardrobe') {
        if (!reply.canSearchWardrobe || reply.outfitAlternative) return;
        stylistQuery = original.stylistQuery ?? original.text;
      } else {
        offerToken = reply.outfitAlternative?.token;
        if (!offerToken) return;
      }
    }

    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      sender: 'user',
      timestamp: timeStr,
      text,
      stylistQuery,
      chatAction: action?.kind,
      offerToken,
      // Фото остаётся в реплике: его видно в чате и после перезагрузки.
      photoUrl: queryImage,
    };

    setThreads((prev) => prev.map((thread) => thread.id === currentId
      ? { ...thread, updatedAt: timeStr, messages: [...thread.messages, userMsg] }
      : thread));

    void requestReply(activeThread, userMsg, context, queryImage);
  };

  const handleAddItem = (item: WardrobeItem) => {
    setWardrobe((prev) => [item, ...prev]);
  };

  const handleDeleteItem = (id: string) => {
    setWardrobe((prev) => prev.filter((i) => i.id !== id));
  };

  const handleUpdateItem = (updatedItem: WardrobeItem) => {
    setWardrobe((prev) => prev.map((item) => (item.id === updatedItem.id ? updatedItem : item)));
    setSelectedItem(updatedItem);
  };

  const handleAskAboutItem = (item: WardrobeItem, occasion?: string) => {
    const contextPrompt = occasion
      ? `Подбери законченный образ для ${occasion} с вещью «${item.title}». С чем из моей капсулы она комбинируется гармоничнее всего?`
      : `Подбери законченный образ с вещью «${item.title}». С чем из моей капсулы она комбинируется гармоничнее всего?`;

    const newId = `thread-${crypto.randomUUID()}`;
    const timeStr = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      sender: 'user',
      timestamp: timeStr,
      text: contextPrompt,
    };

    const newThread: ChatThread = {
      id: newId,
      title: `Образ: ${item.title}`,
      autoTitlePending: true,
      createdAt: 'Только что',
      updatedAt: timeStr,
      messages: [userMsg],
    };

    // Мгновенно переключаем экран в чат на созданный диалог
    setThreads((prev) => [newThread, ...prev]);
    setActiveThreadId(newId);
    setCurrentScreen('atelier');
    setAtelierTab('chat');
    setMobileViewingList(false);
    void requestReply({ ...newThread, messages: [] }, userMsg, occasion ? { occasion } : undefined);
  };

  const handleLogoutClick = () => {
    // Если выходит гость — спрашиваем подтверждение или предлагаем сохранить через регистрацию
    if (currentUser && currentUser.id.startsWith('guest-')) {
      setIsGuestExitModalOpen(true);
      return;
    }
    // Обычный зарегистрированный пользователь выходит напрямую
    executeDirectLogout();
  };

  const executeDirectLogout = () => {
    cancelRequests();
    // Если гость согласился выйти без сохранения — чистим всё
    if (currentUser && currentUser.id.startsWith('guest-')) {
      const guestThreadKey = getUserThreadsKey(currentUser.id);
      const guestWardrobeKey = getUserWardrobeKey(currentUser.id);
      localStorage.removeItem(guestThreadKey);
      localStorage.removeItem(guestWardrobeKey);
      setWardrobe([]);
      setThreads([]);
    }

    // Последние правки переписки успевают уйти на сервер до того, как пропуск будет отозван.
    void pushToServer.current().finally(() => { void logoutUser(); });
    setCurrentUser(null);
    setCurrentScreen('auth');
    setIsGuestExitModalOpen(false);
  };

  // Пропуск перестал действовать (истёк, отозван, сервер его не знает) — возвращаем на вход.
  const endSession = useRef(() => undefined as void);
  useEffect(() => {
    endSession.current = () => {
      cancelRequests();
      void logoutUser();
      setCurrentUser(null);
      setCurrentScreen('auth');
      setIsGuestExitModalOpen(false);
    };
  });
  useEffect(() => {
    const unsubscribe = onSessionExpired(() => endSession.current());
    if (getCurrentUser()) {
      void restoreSession().then((user) => { if (user === null) endSession.current(); });
    }
    return unsubscribe;
  }, []);

  // Когда гость нажимает "Зарегистрироваться и сохранить всё" в модалке выхода
  const handleGuestConvertedToUser = (registeredUser: UserAccount) => {
    cancelRequests();
    // Сохраняем текущий гардероб и текущие чаты гостя под ключом нового пользователя
    const userWardrobeKey = getUserWardrobeKey(registeredUser.id);
    const userThreadKey = getUserThreadsKey(registeredUser.id);

    localStorage.setItem(userWardrobeKey, JSON.stringify(wardrobe));
    localStorage.setItem(userThreadKey, JSON.stringify(threads));

    setCurrentUser(registeredUser);
    setIsGuestExitModalOpen(false);
  };

  return (
    <div className="flex flex-col h-[100dvh] w-screen bg-[#F6F4F0] dark:bg-night-canvas text-[#1E1B18] dark:text-night-fg overflow-hidden font-sans transition-colors duration-150">
      {/* Authentic Luxury Header */}
      <HeaderContent
        currentScreen={currentScreen}
        atelierTab={atelierTab}
        onAtelierTabChange={(tab) => setAtelierTab(tab)}
        wardrobeCount={wardrobe.length}
        savedCount={savedOutfits.length}
        currentUser={currentUser}
        onLogout={handleLogoutClick}
      />

      {/* Main Workspace */}
      <main className="flex-1 flex overflow-hidden">
        {/* VIEW 1: АВТОРИЗАЦИЯ И РЕГИСТРАЦИЯ */}
        {currentScreen === 'auth' && (
          <AuthView
            onSuccess={(user) => {
              setCurrentUser(user);
              if (user.role === 'admin') {
                setCurrentScreen('admin');
              } else {
                setCurrentScreen('atelier');
              }
            }}
            onContinueAsGuest={() => {
              // Номер и пропуск гостя выдаёт сервер; без сервера гость живёт только в браузере.
              void startGuestSession().then((guestUser) => {
                setCurrentUser(guestUser);
                setCurrentScreen('atelier');
              });
            }}
          />
        )}

        {/* VIEW 2: ПОЛНОЦЕННОЕ АТЕЛЬЕ (СТИЛИСТ + ГАРДЕРОБ) */}
        {currentScreen === 'atelier' && (
          <>
            {atelierTab === 'chat' ? (
              <div className="flex-1 flex w-full h-full overflow-hidden">
                {/* Left Column: Telegram-style list in warm cashmere */}
                <div
                  className={`${
                    mobileViewingList ? 'flex' : 'hidden md:flex'
                  } w-full md:w-[300px] lg:w-[340px] xl:w-[360px] shrink-0 h-full border-r border-[#DFD9CF] dark:border-night-divider bg-[#EFECE6] dark:bg-night-sidebar overflow-hidden`}
                >
                  <ChatListSidebar
                    threads={threads}
                    activeThreadId={activeThreadId}
                    onSelectThread={handleSelectThread}
                    onCreateThread={() => handleCreateNewThread()}
                    onDeleteThread={handleDeleteThread}
                    onRenameThread={handleRenameThread}
                  />
                </div>

                {/* Right Column: Clean Conversation */}
                <div
                  className={`${
                    mobileViewingList ? 'hidden md:flex' : 'flex'
                  } flex-1 h-full overflow-hidden`}
                >
                  {activeThread ? (
                    <ChatArea
                      chatTitle={activeThread.title}
                      messages={activeThread.messages}
                      threads={threads}
                      wardrobe={wardrobe}
                      draft={drafts[activeThread.id]}
                      replyLanguage={isReplyLanguage(activeThread.replyLanguage) ? activeThread.replyLanguage : undefined}
                      onReplyLanguageChange={handleReplyLanguageChange}
                      onChatAction={(kind, responseId, label) => handleSendMessage(label, { kind, responseId })}
                      onSendMessage={(text, context, photo) => handleSendMessage(text, undefined, context, photo)}
                      onCreateNewChat={() => handleCreateNewThread()}
                      onSelectItem={(item) => setSelectedItem(item)}
                      showBackButton={true}
                      onOpenChatListModal={() => setMobileViewingList(true)}
                      savedOutfitIds={savedOutfits.map((o) => o.id)}
                      onToggleSaveOutfit={handleToggleSaveOutfit}
                    />
                  ) : (
                    <div className="flex-1 flex items-center justify-center p-8 text-[#7C7469]">
                      <p className="text-sm font-normal">Выберите диалог или создайте новый</p>
                    </div>
                  )}
                </div>
              </div>
            ) : atelierTab === 'wardrobe' ? (
              <div className="flex-1 flex flex-col w-full h-full max-w-7xl mx-auto overflow-hidden px-4 sm:px-8 py-4 sm:py-6">
                <WardrobeSidebar
                  wardrobe={wardrobe}
                  onOpenAddModal={() => setIsAddModalOpen(true)}
                  onDeleteItem={handleDeleteItem}
                  onItemClick={(item) => setSelectedItem(item)}
                  onRestoreDefaultCapsule={handleRestoreDefaultCapsule}
                />
              </div>
            ) : (
              <SavedOutfitsView
                savedOutfits={savedOutfits}
                onRemoveOutfit={handleRemoveSavedOutfit}
                onSelectItem={(item) => setSelectedItem(item)}
                onGoToChat={() => setAtelierTab('chat')}
              />
            )}
          </>
        )}

        {/* VIEW 3: АДМИНИСТРАТИВНАЯ ПАНЕЛЬ RAG */}
        {currentScreen === 'admin' && currentUser && (
          <AdminPanel
            currentUser={currentUser}
            wardrobe={wardrobe}
            threadsCount={threads.length}
            onLogout={handleLogoutClick}
          />
        )}
      </main>

      {/* Modals */}
      <AddItemModal
        isOpen={isAddModalOpen}
        onClose={() => setIsAddModalOpen(false)}
        onAdd={handleAddItem}
      />

      <ItemDetailModal
        item={selectedItem}
        onClose={() => setSelectedItem(null)}
        onAskAboutItem={handleAskAboutItem}
        onUpdateItem={handleUpdateItem}
      />

      {/* Guest Exit Confirmation & Quick Registration Modal */}
      <GuestExitModal
        isOpen={isGuestExitModalOpen}
        onClose={() => setIsGuestExitModalOpen(false)}
        onConfirmExitWithoutSave={executeDirectLogout}
        onRegisterSuccess={handleGuestConvertedToUser}
        itemsCount={wardrobe.length}
        chatsCount={threads.length}
      />
    </div>
  );
}

export function App() {
  return (
    <ThemeProvider>
      <MainApp />
    </ThemeProvider>
  );
}

export default App;
