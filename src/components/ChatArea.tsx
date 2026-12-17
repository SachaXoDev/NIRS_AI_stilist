import { useState, useRef, useEffect, useMemo } from 'react';
import { isReplyLanguage, REPLY_LANGUAGE_LABELS } from '../types';
import type { ChatAction, ChatMessage, ChatThread, WardrobeItem, OutfitLook, ReplyLanguage, StylistStage } from '../types';
import { OutfitCard, itemFallbackImage } from './OutfitCard';
import { Send, Menu, Paperclip } from 'lucide-react';
import { WeatherPicker } from './WeatherPicker';
import { getChatSuggestions } from '../services/chatSuggestions';
import { prepareWardrobePhoto, WARDROBE_PHOTO_ACCEPT } from '../services/wardrobeRecognition';

const STAGE_LABELS: Record<StylistStage, string> = {
  conversation: 'Стилист готовит совет…',
  retrieval: 'Ищем вещи в вашем гардеробе…',
  generation: 'Собираем образ…',
  validation: 'Проверяем образ…',
};

const OFFER_ACTIONS = ['accept_alternative', 'decline_alternative'] as const;
const SEARCH_ACTIONS = ['search_wardrobe'] as const;

interface ChatAreaProps {
  chatTitle: string;
  messages: ChatMessage[];
  threads: readonly ChatThread[];
  wardrobe: readonly WardrobeItem[];
  draft?: ChatMessage;
  replyLanguage?: ReplyLanguage;
  onReplyLanguageChange: (language: ReplyLanguage | undefined) => void;
  onChatAction: (action: ChatAction, responseId: string, label: string) => void;
  onSendMessage: (text: string, context?: { weather?: string }, queryImage?: string) => void;
  onCreateNewChat: () => void;
  onSelectItem: (item: WardrobeItem) => void;
  onOpenChatListModal?: () => void;
  showBackButton?: boolean;
  savedOutfitIds?: string[];
  onToggleSaveOutfit?: (outfit: OutfitLook) => void;
}

export const ChatArea = ({
  chatTitle,
  messages,
  threads,
  wardrobe,
  draft,
  replyLanguage,
  onReplyLanguageChange,
  onChatAction,
  onSendMessage,
  onSelectItem,
  onOpenChatListModal,
  savedOutfitIds = [],
  onToggleSaveOutfit,
}: ChatAreaProps) => {
  const [inputText, setInputText] = useState('');
  const [photo, setPhoto] = useState<string>();
  const [photoError, setPhotoError] = useState('');
  const [preparingPhoto, setPreparingPhoto] = useState(false);
  const photoInput = useRef<HTMLInputElement>(null);

  const attachPhoto = async (file: File) => {
    setPreparingPhoto(true);
    setPhotoError('');
    try {
      const prepared = await prepareWardrobePhoto(file, AbortSignal.timeout(30_000), false);
      setPhoto(prepared.preview);
    } catch (error) {
      setPhotoError(error instanceof Error ? error.message : 'Не удалось подготовить фото.');
    } finally {
      setPreparingPhoto(false);
    }
  };
  const weatherPromptRef = useRef('');
  const weatherContextRef = useRef('');
  const inputRef = useRef<HTMLInputElement>(null);
  const messagesRef = useRef<HTMLDivElement>(null);
  const isLoading = Boolean(draft);
  const latest = messages.at(-1);
  const latestUser = messages.at(-2);
  const actionableReply = !isLoading && latest?.sender === 'assistant' && !latest.suggestedOutfit &&
    latestUser?.sender === 'user' ? latest : undefined;
  const suggestions = useMemo(() => getChatSuggestions(threads, messages, wardrobe), [threads, messages, wardrobe]);

  useEffect(() => {
    const list = messagesRef.current;
    list?.scrollTo({ top: list.scrollHeight, behavior: draft ? 'instant' : 'smooth' });
  }, [messages, draft]);

  const insertWeather = (text: string, weather: string) => {
    const previous = weatherPromptRef.current;
    weatherPromptRef.current = text;
    weatherContextRef.current = weather;
    setInputText((draftText) => {
      const note = previous && draftText.endsWith(previous) ? draftText.slice(0, -previous.length) : draftText;
      return note.trim() ? `${note.trimEnd()} ${text}` : text;
    });
    inputRef.current?.focus();
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if ((!inputText.trim() && !photo) || isLoading || preparingPhoto) return;
    // Погода из панели уходит ещё и структурированным полем context.weather, а не только текстом.
    const weather = weatherContextRef.current.trim();
    onSendMessage(inputText.trim() || 'Найди похожие вещи по фото', weather ? { weather } : undefined, photo);
    setPhoto(undefined);
    setPhotoError('');
    weatherPromptRef.current = '';
    weatherContextRef.current = '';
    setInputText('');
    inputRef.current?.focus({ preventScroll: true });
  };

  return (
    <div className="flex-1 flex flex-col h-full bg-[#F6F4F0] dark:bg-night-canvas overflow-hidden relative">
      {/* Top Header */}
      <div className="min-h-14 sm:min-h-16 gap-2 border-b border-[#DFD9CF] dark:border-night-divider px-4 sm:px-8 flex items-center justify-between shrink-0 bg-[#F6F4F0]/90 dark:bg-night-canvas/90 backdrop-blur-md z-10">
        <div className="flex items-center gap-3 min-w-0">
          {onOpenChatListModal && (
            <button
              onClick={onOpenChatListModal}
              title="Открыть список диалогов"
              className="md:hidden p-1.5 -ml-1 text-[#1E1B18] dark:text-night-fg"
            >
              <Menu className="w-4 h-4" />
            </button>
          )}

          <h2 className="text-xs sm:text-sm font-medium tracking-normal text-[#1E1B18] dark:text-night-fg truncate">
            {chatTitle}
          </h2>
        </div>
        <label className="flex shrink-0 flex-col items-end gap-0.5 sm:flex-row sm:items-center sm:gap-2 text-[10px] sm:text-xs text-[#6B6359] dark:text-night-muted">
          <span>Язык ответа</span>
          <select
            data-testid="reply-language-select"
            value={replyLanguage ?? 'auto'}
            onChange={(e) => onReplyLanguageChange(isReplyLanguage(e.target.value) ? e.target.value : undefined)}
            className="max-w-full border border-[#DFD9CF] bg-[#FCFAF7] px-2 py-1 text-[11px] text-[#1E1B18] focus-visible:outline focus-visible:outline-offset-1 focus-visible:outline-[#1E1B18] dark:border-night-divider dark:bg-night-field dark:text-night-fg dark:focus-visible:outline-night-accent"
          >
            <option value="auto">Авто</option>
            {Object.entries(REPLY_LANGUAGE_LABELS).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
      </div>

      {/* Messages Scroll View */}
      <div ref={messagesRef} className="relative min-h-0 flex-1 overflow-y-auto px-4 sm:px-12 py-6 sm:py-8 space-y-6">
        {(draft?.text ? [...messages, draft] : messages).map((message) => {
          const isUser = message.sender === 'user';
          const actions = actionableReply?.id === message.id
            ? message.outfitAlternative?.token ? OFFER_ACTIONS
              : message.canSearchWardrobe && !message.outfitAlternative ? SEARCH_ACTIONS : undefined
            : undefined;
          return (
            <div
              key={message.id}
              className={`flex gap-3 max-w-3xl mx-auto ${
                isUser ? 'justify-end' : 'justify-start'
              }`}
            >
              <div
                className={`flex flex-col w-full sm:max-w-xl ${
                  isUser ? 'items-end' : 'items-start'
                }`}
              >
                {/* 12 STOREEZ Tactile Aesthetic: Warm cashmere, ivory & deep espresso */}
                <div
                  className={`p-4 sm:p-5 leading-relaxed text-xs sm:text-sm ${
                    isUser
                      ? 'bg-[#1E1B18] dark:bg-night-message text-[#F7F5F0] dark:text-night-fg font-normal shadow-xs'
                      : 'bg-[#FCFAF7] dark:bg-night-panel text-[#1E1B18] dark:text-night-fg font-normal border border-[#DFD9CF] dark:border-night-divider'
                  }`}
                >
                  {message.photoUrl && (
                    <img
                      src={message.photoUrl}
                      alt="Прикреплённое фото"
                      className="mb-3 max-h-48 w-auto object-cover border border-[#3A3632] dark:border-night-outline"
                    />
                  )}
                  <p className="whitespace-pre-line leading-relaxed">{message.text}</p>

                  {Boolean(message.similarItemIds?.length) && (
                    <div className="mt-3 grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                      {message.similarItemIds?.map((id) => {
                        const item = wardrobe.find((entry) => entry.id === id);
                        if (!item) return null;
                        const fallbackSvg = itemFallbackImage(item.category);
                        return (
                          <button
                            key={id}
                            type="button"
                            onClick={() => onSelectItem(item)}
                            className="group flex flex-col bg-[#F6F4F0] dark:bg-night-panel border border-[#EBE7DF] dark:border-night-divider text-left cursor-pointer"
                          >
                            <div className="aspect-[3/4] w-full overflow-hidden bg-[#ECE7DE] dark:bg-night-image flex items-center justify-center p-2">
                              <img
                                src={item.imageUrl || fallbackSvg}
                                alt={item.title}
                                onError={(e) => {
                                  (e.currentTarget as HTMLImageElement).src = fallbackSvg;
                                }}
                                className="h-full w-full object-contain group-hover:scale-102 transition-transform duration-300"
                              />
                            </div>
                            <div className="p-2 flex flex-col">
                              <span className="text-[11px] font-normal text-[#1E1B18] dark:text-night-fg line-clamp-1">
                                {item.title}
                              </span>
                              <span className="text-[10px] text-[#7C7469] dark:text-night-muted mt-0.5">
                                {item.color}
                              </span>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}
                  {/* Generated Outfit */}
                  {message.suggestedOutfit && (
                    <OutfitCard
                      outfit={message.suggestedOutfit}
                      onSelectItem={onSelectItem}
                      isSaved={savedOutfitIds.includes(message.suggestedOutfit.id)}
                      onToggleSave={onToggleSaveOutfit}
                    />
                  )}
                  {actions && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      {actions.map((action) => {
                        const shoeOffer = message.outfitAlternative?.slot === 'shoes';
                        const offerQuery = message.outfitAlternative?.query ?? latestUser?.stylistQuery ?? latestUser?.text ?? '';
                        const keepsSlides = shoeOffer && /шл[её]п[кп]/i.test(offerQuery);
                        const label = action === 'search_wardrobe' ? 'Подобрать из моего гардероба'
                          : action === 'accept_alternative' ? (shoeOffer ? 'Собрать с этой парой' : 'Собрать с этой вещью')
                          : keepsSlides ? 'Оставить шлёпки' : 'Оставить требования';
                        return (
                          <button
                            key={action}
                            type="button"
                            data-chat-action={action}
                            onClick={() => onChatAction(action, message.id, label)}
                            className="cursor-pointer border border-[#DFD9CF] bg-[#ECE7DF] px-3 py-1.5 text-left text-[11px] text-[#38332E] transition-colors hover:bg-[#E2DCCF] dark:border-night-divider dark:bg-night-field dark:text-night-secondary dark:hover:bg-night-hover"
                          >
                            {label}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                <span className="text-[10px] text-[#8A8175] dark:text-night-muted mt-1.5 px-0.5">
                  {message.timestamp}
                  {message.diagnostics?.source && (
                    <span className="ml-2">
                      {[`источник: ${message.diagnostics.source}`, message.diagnostics.retriever && `поиск: ${message.diagnostics.retriever}`, message.diagnostics.llmModel && `модель: ${message.diagnostics.llmModel}`]
                        .filter(Boolean).join(' · ')}
                    </span>
                  )}
                </span>
              </div>
            </div>
          );
        })}

        {/* Loading Indicator */}
        <div role="status" aria-atomic="true" className={isLoading ? 'flex max-w-3xl mx-auto justify-start' : 'sr-only'}>
          {isLoading && (
            <div className="bg-[#FCFAF7] dark:bg-night-panel border border-[#DFD9CF] dark:border-night-divider p-3 text-xs text-[#6B6359] dark:text-night-muted flex items-center gap-2">
              <span aria-hidden="true" className="w-1.5 h-1.5 rounded-full bg-[#1E1B18] dark:bg-night-accent motion-safe:animate-pulse" />
              <span>{draft?.loadingStage ? STAGE_LABELS[draft.loadingStage] : 'Стилист готовит ответ…'}</span>
            </div>
          )}
        </div>
      </div>

      {/* Input area */}
      <div className="shrink-0 p-4 sm:p-6 border-t border-[#DFD9CF] dark:border-night-divider bg-[#F6F4F0] dark:bg-night-canvas">
        <div className="max-w-3xl mx-auto space-y-3">
          {/* Quick Ideas */}
          <WeatherPicker disabled={isLoading} onUse={insertWeather}>
            {suggestions.map((prompt) => (
              <button
                type="button"
                key={prompt.text}
                disabled={isLoading}
                onClick={() => onSendMessage(prompt.text)}
                className="shrink-0 cursor-pointer whitespace-nowrap border border-[#DFD9CF] bg-[#ECE7DF] px-3 py-1.5 text-[11px] text-[#38332E] transition-colors hover:bg-[#E2DCCF] disabled:opacity-40 dark:border-night-divider dark:bg-night-field dark:text-night-secondary dark:hover:bg-night-hover"
              >
                {prompt.title}
              </button>
            ))}
          </WeatherPicker>

          {photoError && <p role="alert" className="mb-2 text-sm">{photoError}</p>}
          {photo && (
            <div className="mb-2 flex items-center gap-2">
              <img src={photo} alt="Прикреплённое фото" className="h-14 w-14 object-cover" />
              <button type="button" className="text-sm underline" onClick={() => setPhoto(undefined)}>Убрать фото</button>
            </div>
          )}
          {/* Form */}
          <form onSubmit={handleSubmit} className="relative flex items-center">
            <input ref={photoInput} type="file" accept={WARDROBE_PHOTO_ACCEPT} hidden onChange={(event) => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = '';
              if (file) void attachPhoto(file);
            }} />
            <button type="button" aria-label="Прикрепить фото" disabled={isLoading || preparingPhoto}
              className="absolute left-2 p-1.5 disabled:opacity-30" onClick={() => photoInput.current?.click()}>
              <Paperclip className="w-4 h-4" />
            </button>
            <input
              ref={inputRef}
              type="text"
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              maxLength={2000}
              placeholder="Спросите стилиста (например: «С чем носить тренч?»)..."
              className="w-full bg-[#FCFAF7] dark:bg-night-field border border-[#DFD9CF] dark:border-night-outline focus:border-[#1E1B18] dark:focus:border-night-accent pl-10 py-3 pr-12 text-xs sm:text-sm text-[#1E1B18] dark:text-night-fg placeholder-[#8A8175] dark:placeholder-night-muted focus:outline-none transition-colors"
            />
            <button
              type="submit"
              aria-label="Отправить сообщение"
              disabled={(!inputText.trim() && !photo) || isLoading || preparingPhoto}
              className="absolute right-2 p-1.5 bg-[#1E1B18] dark:bg-night-accent text-[#F7F5F0] dark:text-night-ink hover:opacity-85 disabled:opacity-30 disabled:cursor-not-allowed transition-opacity"
            >
              <Send className="w-3.5 h-3.5" />
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
