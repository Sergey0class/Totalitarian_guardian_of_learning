// Шапка Web UI: заголовок текущей вкладки, строка дня (дата · состояние ·
// «чистыми X из Y» · списано · штрафной день) и служебные кнопки —
// «Открыть браузер», обновление, тема, колокольчик с бейджем непрочитанных.
// Кнопок смены здесь нет (v1.8.0): они на пульте дня и в расширении.
// Читает из status: date, state, unuseful, norm_s, penalty_day.
import {
  Bell,
  ExternalLink,
  Menu,
  Moon,
  RefreshCw,
  Sun,
} from "lucide-react";
import type { LiveStatus, NavTab, UiPrefs } from "../types/hranitel.ts";
import { dayStateTitle, formatDuration } from "../utils/formatters.ts";
import { useLiveStatus } from "../utils/useLiveStatus.ts";

interface TopBarProps {
  activeTab: NavTab;
  status: LiveStatus;
  uiPrefs: UiPrefs;
  unreadCount: number;
  busy: boolean;
  onOpenMobile: () => void;
  onPulseAction: (cmd: string) => void;
  onToggleTheme: () => void;
  onOpenNotifications: () => void;
  onRefresh: () => void;
  onLaunchBrowser: () => void;
}

// Заголовок шапки для каждой вкладки (ключи — значения NavTab).
const TAB_TITLES: Record<NavTab, string> = {
  dashboard: "Пульт дня",
  visual: "Визуал и уведомления",
  rules: "Настройки и правила года",
  journal: "Журнал, отчёты и апелляции",
  calendar: "Календарь цикла и отпуск",
  diagnostics: "Диагностика и логи системы",
};

// v1.8.0 (чистка по ТЗ п.6): кнопки смены больше НЕ дублируются в
// шапке — они на пульте дня и в расширении; шапка показывает статус,
// «Открыть браузер» и служебные кнопки.
export function TopBar({
  activeTab,
  status,
  uiPrefs,
  unreadCount,
  busy,
  onOpenMobile,
  onToggleTheme,
  onOpenNotifications,
  onRefresh,
  onLaunchBrowser,
}: TopBarProps) {
  // Чистая работа (минус неполезные сайты); фолбэк — полный таймер.
  const live = useLiveStatus(status);
  const clean = live.unuseful?.clean_work_s ?? live.work_s;

  return (
    <header className="sticky top-0 z-30 flex min-h-16 items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-2 dark:border-slate-800 dark:bg-slate-900 sm:px-6">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobile}
          aria-label="Открыть навигацию"
          className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100 lg:hidden dark:text-slate-300 dark:hover:bg-slate-800"
        >
          <Menu className="h-5 w-5" />
        </button>
        <div className="min-w-0">
          <h1 className="truncate font-display text-base font-bold text-slate-900 sm:text-lg dark:text-slate-100">
            {TAB_TITLES[activeTab]}
          </h1>
          <div className="hidden items-center gap-2 text-[13px] text-slate-600 sm:flex dark:text-slate-300">
            <span className="font-mono-num">{status.date}</span>
            <span>·</span>
            <span className="font-medium">
              {dayStateTitle(
                status.state,
                uiPrefs.customLabels.workLabel,
                uiPrefs.customLabels.breakLabel,
              )}
            </span>
            <span>·</span>
            <span className="font-mono-num font-semibold text-slate-900 dark:text-slate-100">
              чистыми {formatDuration(clean, uiPrefs.timeFormat, false)} /{" "}
              {formatDuration(status.norm_s, uiPrefs.timeFormat, false)}
            </span>
            {status.unuseful?.s >= 60 && (
              <span className="font-semibold text-rose-600 dark:text-rose-400">
                (списано {formatDuration(status.unuseful.s, uiPrefs.timeFormat, false)})
              </span>
            )}
            {status.penalty_day && (
              <>
                <span>·</span>
                <span className="font-semibold text-rose-600 dark:text-rose-400">
                  Штрафной день
                </span>
              </>
            )}
          </div>
        </div>
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={onLaunchBrowser}
          title="Открыть браузер с этой панелью"
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-[13px] font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
        >
          <ExternalLink className="h-4 w-4" />
          <span className="hidden sm:inline">Открыть браузер</span>
        </button>

        <button
          type="button"
          onClick={onRefresh}
          title="Обновить данные"
          aria-label="Обновить данные"
          className="rounded-lg border border-slate-200 p-2 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          <RefreshCw className={`h-4 w-4 ${busy ? "animate-spin" : ""}`} />
        </button>

        <button
          type="button"
          onClick={onToggleTheme}
          title={uiPrefs.theme === "dark" ? "Светлая тема" : "Тёмная тема"}
          aria-label="Переключить тему"
          className="rounded-lg border border-slate-200 p-2 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          {uiPrefs.theme === "dark" ? (
            <Sun className="h-4 w-4" />
          ) : (
            <Moon className="h-4 w-4" />
          )}
        </button>

        <button
          type="button"
          onClick={onOpenNotifications}
          aria-label="Открыть уведомления"
          className="relative rounded-lg border border-slate-200 p-2 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          <Bell className="h-4 w-4" />
          {unreadCount > 0 && (
            <span className="font-mono-num absolute -right-1.5 -top-1.5 flex h-5 min-w-5 items-center justify-center rounded-full bg-amber-500 px-1 text-[11px] font-bold text-white">
              {unreadCount > 99 ? "99+" : unreadCount}
            </span>
          )}
        </button>
      </div>
    </header>
  );
}
