// Переиспользуемые оверлеи App: баннер «СМЕНА НЕ НАЧАТА», модальная капча
// «Ты здесь?» (центр, затемнение, отсчёт), стек тостов без автоскрытия и
// центр уведомлений (drawer). Собственного состояния почти нет — всё
// приходит пропсами из App; читают status/captcha/notifications.
import { AlertTriangle, Bell, CheckCheck, Play, Send, ShieldAlert, X } from "lucide-react";
import type { LiveStatus, NotificationItem, UiPrefs } from "../types/hranitel.ts";
import { formatDuration, formatShortClock, getAccentClasses } from "../utils/formatters.ts";
import { useLiveStatus } from "../utils/useLiveStatus.ts";

// ---------------------------------------------------------- смена не начата

interface ShiftBannerProps {
  status: LiveStatus;
  busy: boolean;
  onStart: () => void;
}

/** v1.8.0: «СМЕНА НЕ НАЧАТА» — только в рабочие дни цикла (в выходные
 *  и отпуск напоминаний нет). Исчезает после старта любым способом:
 *  кнопка здесь, пульт дня, расширение или терминал. */
export function ShiftNotStartedBanner({ status, busy, onStart }: ShiftBannerProps) {
  if (!status.shift_not_started || status.state !== "none") return null;
  return (
    <div
      role="alert"
      className="flex flex-col gap-3 border-b border-amber-300 bg-amber-100 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-6 dark:border-amber-700/60 dark:bg-amber-900/40"
    >
      <div className="flex items-center gap-3">
        <AlertTriangle className="h-5 w-5 shrink-0 text-amber-700 dark:text-amber-400" />
        <div className="text-sm font-bold text-amber-950 dark:text-amber-100">
          СМЕНА НЕ НАЧАТА — запустите смену
          <span className="ml-2 hidden font-medium opacity-80 sm:inline">
            (норма не копится сама: {formatDuration(status.norm_s, "human", false)})
          </span>
        </div>
      </div>
      <button
        type="button"
        disabled={busy}
        onClick={onStart}
        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-amber-600 px-4 py-2 text-sm font-bold text-white hover:bg-amber-700 disabled:opacity-50"
      >
        <Play className="h-4 w-4" />
        Начать смену
      </button>
    </div>
  );
}

// ---------------------------------------------------------- капча: модаль

interface CaptchaModalProps {
  status: LiveStatus;
  busy: boolean;
  onConfirm: () => void;
}

/** v1.8.0: проверка присутствия — окно ПО ЦЕНТРУ с затемнением и
 *  обратным отсчётом (решение владельца по ТЗ), а не баннер.
 *  «Я здесь» в любом из трёх мест (страница браузера, Web UI, окно
 *  агента на рабочем столе) снимает проверку везде. */
export function CaptchaModal({ status, busy, onConfirm }: CaptchaModalProps) {
  // Отсчёт капчи — живой: тик нужен только пока окно висит.
  const live = useLiveStatus(status, status.captcha.pending);
  const captcha = live.captcha;
  if (!captcha.pending) return null;
  const isSudden = captcha.kind === "sudden";
  const left = Math.max(0, captcha.deadline_in ?? captcha.window_s);
  const leftMin = Math.floor(left / 60);
  const leftSec = Math.floor(left % 60);
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-slate-950/60" />
      <div
        role="alertdialog"
        aria-modal="true"
        className="relative w-full max-w-xl rounded-2xl border-t-8 border-rose-600 bg-white p-8 text-center shadow-2xl dark:bg-slate-900"
      >
        <ShieldAlert className="mx-auto h-12 w-12 text-rose-600" />
        <h2 className="mt-3 font-display text-2xl font-extrabold text-slate-900 sm:text-3xl dark:text-slate-100">
          {isSudden ? "ВНЕЗАПНАЯ ПРОВЕРКА" : "Ты здесь?"}
        </h2>
        <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
          Подтверди, что ты за столом. Кнопка прощает тишину: чтение
          и размышление — работа, не отсутствие.
        </p>
        <div className="mt-5 font-mono-num text-5xl font-extrabold tabular-nums text-rose-600 dark:text-rose-400">
          {leftMin}:{String(leftSec).padStart(2, "0")}
        </div>
        <div className="mt-1 text-[13px] text-slate-500 dark:text-slate-400">
          осталось до списания — таймер закроет окно сам, если просрочить
        </div>
        <button
          type="button"
          // v1.8.0-ревью: глобальный busy держится всю длину «Вечернего
          // отчёта»/сводки (ИИ-судья может думать минутами) — кнопка
          // «Я здесь» оставалась серой, и проверка сгорала. Капчу нельзя
          // блокировать чужим действием.
          onClick={onConfirm}
          className="mt-6 w-full rounded-xl bg-emerald-600 px-6 py-4 text-lg font-bold text-white hover:bg-emerald-700 disabled:opacity-50"
        >
          Я здесь
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------- стек уведомлений

export interface LiveToast {
  id: string;
  title: string;
  message: string;
  severity: "info" | "success" | "warn" | "error";
  /** id серверного уведомления (для отметки «прочитано» крестиком) */
  notifId?: string;
}

interface ToastStackProps {
  toasts: LiveToast[];
  onDismiss: (id: string) => void;
  onCloseAll: () => void;
}

/** v1.8.0: уведомления НЕ исчезают сами никогда (решение владельца):
 *  крестик у каждого, «Закрыть всё» — когда их две и больше. */
export function ToastStack({ toasts, onDismiss, onCloseAll }: ToastStackProps) {
  if (toasts.length === 0) return null;
  return (
    <div className="fixed bottom-4 right-4 z-50 flex w-96 max-w-[calc(100vw-2rem)] flex-col gap-2">
      {toasts.map((t) => {
        const tone =
          t.severity === "error"
            ? "border-rose-300 bg-rose-50 text-rose-950 dark:border-rose-700 dark:bg-rose-950 dark:text-rose-100"
            : t.severity === "warn"
              ? "border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100"
              : t.severity === "success"
                ? "border-emerald-300 bg-emerald-50 text-emerald-950 dark:border-emerald-700 dark:bg-emerald-950 dark:text-emerald-100"
                : "border-slate-200 bg-white text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100";
        return (
          <div
            key={t.id}
            className={`flex items-start justify-between gap-2.5 rounded-lg border p-3.5 shadow-lg ${tone}`}
          >
            <div className="min-w-0">
              <div className="text-sm font-bold">{t.title}</div>
              <div className="mt-0.5 text-[13px] opacity-90">{t.message}</div>
            </div>
            <button
              type="button"
              onClick={() => onDismiss(t.id)}
              aria-label="Закрыть уведомление"
              className="rounded p-1 opacity-70 hover:opacity-100"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        );
      })}
      {toasts.length >= 2 && (
        <button
          type="button"
          onClick={onCloseAll}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-[13px] font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
        >
          Закрыть всё
        </button>
      )}
    </div>
  );
}

// ---------------------------------------------------------- центр уведомлений

interface NotificationDrawerProps {
  open: boolean;
  notifications: NotificationItem[];
  uiPrefs: UiPrefs;
  onClose: () => void;
  onMarkAllRead: () => void;
  onSendTest: () => void;
}

/** Центр уведомлений: полный список (прочитанные приглушены), тестовая
 *  отправка и «Прочитать все» (POST /api/notifications/read-all). */
export function NotificationDrawer({
  open,
  notifications,
  uiPrefs,
  onClose,
  onMarkAllRead,
  onSendTest,
}: NotificationDrawerProps) {
  if (!open) return null;
  const accent = getAccentClasses(uiPrefs.accentColor);
  // Список мог разрастись за год: рисуем только последние 100, чтобы
  // открытие «колокольчика» не подвешивало панель на слабом железе.
  const visible = notifications.slice(0, 100);

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="fixed inset-0 bg-slate-950/40" onClick={onClose} />
      <div className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-slate-200 bg-white shadow-xl dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div className="flex items-center gap-2">
            <Bell className="h-4 w-4 text-slate-500" />
            <h2 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              Центр уведомлений
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть центр уведомлений"
            className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-5 py-3 dark:border-slate-800">
          <button
            type="button"
            onClick={onSendTest}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-[13px] font-semibold ${accent.button}`}
          >
            <Send className="h-3.5 w-3.5" />
            <span>Тестовое уведомление</span>
          </button>
          <button
            type="button"
            onClick={onMarkAllRead}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-2 text-[13px] font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <CheckCheck className="h-3.5 w-3.5" />
            <span>Прочитать все</span>
          </button>
        </div>

        <div className="flex-1 divide-y divide-slate-200 overflow-y-auto dark:divide-slate-800">
          {visible.length === 0 ? (
            <div className="px-5 py-12 text-center text-sm text-slate-500 dark:text-slate-400">
              Уведомлений пока нет.
            </div>
          ) : (
            visible.map((n) => (
              <div
                key={n.id}
                className={`px-5 py-4 ${
                  n.read
                    ? "opacity-80"
                    : "bg-slate-50/80 dark:bg-slate-800/45"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="flex items-center gap-1.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
                    {n.severity === "error" || n.severity === "warn" ? (
                      <AlertTriangle className="h-4 w-4 shrink-0 text-amber-500" />
                    ) : null}
                    {n.title}
                  </span>
                  <span className="font-mono-num text-[13px] text-slate-500 dark:text-slate-400">
                    {formatShortClock(n.ts)}
                  </span>
                </div>
                <p className="mt-1 text-[13px] text-slate-700 dark:text-slate-300">
                  {n.message}
                </p>
              </div>
            ))
          )}
          {notifications.length > visible.length && (
            <div className="px-5 py-3 text-center text-xs text-slate-500 dark:text-slate-400">
              Показаны последние {visible.length} из {notifications.length}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
