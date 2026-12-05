// Боковая навигация: шесть экранов + кнопка «Инструкция»; внизу сводка —
// состояние дня, XP нормы/пропусков, таймер выключения звука. Разметка
// content одна на две панели: статичную (≥lg) и мобильную (mobileOpen,
// клик по затемнению закрывает). Читает status: year_day, year_total,
// schedule, state, xp_norm, xp_skip, sound_active, sound_off.
import {
  Activity,
  BookOpen,
  CalendarDays,
  FileText,
  Gauge,
  SlidersHorizontal,
  Sparkles,
  VolumeX,
  X,
} from "lucide-react";
import type {
  LiveStatus,
  NavTab,
  UiPrefs,
} from "../types/hranitel.ts";
import { dayStateTitle, formatDuration, getAccentClasses } from "../utils/formatters.ts";
import { useLiveStatus } from "../utils/useLiveStatus.ts";

interface SidebarProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  status: LiveStatus;
  uiPrefs: UiPrefs;
  unreadCount: number;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  onOpenDocs: () => void;
}

// Пункты навигации: id — значение NavTab, иконки из lucide-react.
const NAV_ITEMS: { id: NavTab; label: string; icon: typeof Gauge }[] = [
  { id: "dashboard", label: "Пульт дня", icon: Gauge },
  { id: "visual", label: "Визуал и уведомления", icon: Sparkles },
  { id: "rules", label: "Настройки и правила", icon: SlidersHorizontal },
  { id: "journal", label: "Журнал и апелляции", icon: FileText },
  { id: "calendar", label: "Календарь и отпуск", icon: CalendarDays },
  { id: "diagnostics", label: "Диагностика и логи", icon: Activity },
];

export function Sidebar({
  activeTab,
  onSelectTab,
  status,
  uiPrefs,
  unreadCount,
  mobileOpen,
  onCloseMobile,
  onOpenDocs,
}: SidebarProps) {
  const accent = getAccentClasses(uiPrefs.accentColor);
  const compact = uiPrefs.density === "compact";
  // Живой тик нужен сайдбару только для обратного отсчёта выключенного
  // звука; без активной санкции дерево навигации не перерисовывается
  // каждую секунду (v1.14.6, баг-лист №4).
  const live = useLiveStatus(status, status.sound_active);

  // Тело панели — общее для десктопного aside и мобильного overlay.
  const content = (
    <div className="flex h-full flex-col border-r border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
      <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
        <div className="min-w-0">
          <div className="truncate font-display text-base font-bold tracking-tight text-slate-900 dark:text-slate-100">
            {uiPrefs.customLabels.appTitle || "Хранитель оболочки"}
          </div>
          <div className="mt-0.5 font-mono-num text-[13px] text-slate-600 dark:text-slate-300">
            {status.year_day
              ? `День ${status.year_day}/${status.year_total} · цикл ${status.schedule[0]}+${status.schedule[1]}`
              : "Год не инициализирован"}
          </div>
        </div>
        <button
          type="button"
          onClick={onCloseMobile}
          aria-label="Закрыть меню"
          className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 lg:hidden dark:text-slate-400 dark:hover:bg-slate-800"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      <nav className={`flex-1 space-y-1 overflow-y-auto ${compact ? "p-2.5" : "p-3.5"}`}>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                onSelectTab(item.id);
                onCloseMobile();
              }}
              className={`flex w-full items-center justify-between rounded-lg px-3 ${
                compact ? "py-2 text-[13px]" : "py-2.5 text-sm"
              } font-medium transition-colors ${
                isActive
                  ? accent.activeNav
                  : "text-slate-700 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800/70 dark:hover:text-slate-100"
              }`}
            >
              <span className="flex items-center gap-2.5 truncate">
                <Icon className="h-4 w-4 shrink-0" />
                <span className="truncate">{item.label}</span>
              </span>
              {item.id === "visual" && unreadCount > 0 && (
                <span className="font-mono-num text-xs font-bold text-amber-600 dark:text-amber-400">
                  {unreadCount}
                </span>
              )}
            </button>
          );
        })}

        <div className="pt-2">
          <button
            type="button"
            onClick={() => {
              onOpenDocs();
              onCloseMobile();
            }}
            className={`flex w-full items-center gap-2.5 rounded-lg border border-slate-200 px-3 ${
              compact ? "py-2 text-[13px]" : "py-2.5 text-sm"
            } font-medium text-slate-700 transition-colors hover:bg-slate-50 hover:text-slate-900 dark:border-slate-800 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-slate-100`}
          >
            <BookOpen className="h-4 w-4 shrink-0 text-slate-500 dark:text-slate-400" />
            <span>Инструкция</span>
          </button>
        </div>
      </nav>

      <div className="border-t border-slate-200 px-4 py-4 text-[13px] dark:border-slate-800">
        <div className="flex items-center justify-between text-slate-700 dark:text-slate-300">
          <span>Состояние</span>
          <span className="font-semibold text-slate-900 dark:text-slate-100">
            {dayStateTitle(
              status.state,
              uiPrefs.customLabels.workLabel,
              uiPrefs.customLabels.breakLabel,
            )}
          </span>
        </div>
        <div className="mt-1.5 flex items-center justify-between text-slate-600 dark:text-slate-300">
          <span>XP норма / пропуск</span>
          <span className="font-mono-num font-semibold text-slate-900 dark:text-slate-100">
            {Number(status.xp_norm ?? 0).toFixed(1)} / {Number(status.xp_skip ?? 0).toFixed(1)}
          </span>
        </div>
        {status.sound_active && (
          <div className="mt-2 flex items-center gap-1.5 font-medium text-rose-600 dark:text-rose-400">
            <VolumeX className="h-4 w-4 shrink-0" />
            <span className="font-mono-num truncate">
              Звук выкл: {formatDuration(live.sound_off, uiPrefs.timeFormat, false)}
            </span>
          </div>
        )}
      </div>
    </div>
  );

  return (
    <>
      <aside className="sticky top-0 hidden h-screen w-68 shrink-0 lg:block">{content}</aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-950/45"
            onClick={onCloseMobile}
          />
          <aside className="relative z-50 w-76 max-w-[85vw]">{content}</aside>
        </div>
      )}
    </>
  );
}
