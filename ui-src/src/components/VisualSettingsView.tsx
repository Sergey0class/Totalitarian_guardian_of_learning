// Экран «Визуал и уведомления»: тема, размер шрифта, акцент, плотность,
// формат времени, шкалы XP, частота автообновления, пользовательские
// подписи, тумблеры виджетов и уведомлений. Каждое переключение сразу
// уходит в onSavePrefs (POST /api/ui-prefs, сброс — {reset: true});
// «Тест уведомления» — /api/notifications/test.
import { useEffect, useState } from "react";
import { BellRing, Eye, Palette, RotateCcw, Save } from "lucide-react";
import type {
  AccentColor,
  DensityMode,
  FontScale,
  RefreshIntervalSec,
  ThemeMode,
  TimeFormatMode,
  UiPrefs,
  VisibleWidgets,
  XpDisplayMode,
} from "../types/hranitel.ts";
import { getAccentClasses } from "../utils/formatters.ts";

interface VisualSettingsViewProps {
  uiPrefs: UiPrefs;
  busy: boolean;
  onSavePrefs: (patch: Partial<UiPrefs> | { reset: boolean }) => void;
  onSendTestNotification: () => void;
}

// Пять цветовых акцентов (классы кнопок/полос — getAccentClasses).
const ACCENT_OPTIONS: { id: AccentColor; label: string; dot: string }[] = [
  { id: "emerald", label: "Изумруд", dot: "bg-emerald-500" },
  { id: "cobalt", label: "Кобальт", dot: "bg-blue-500" },
  { id: "amber", label: "Янтарь", dot: "bg-amber-500" },
  { id: "crimson", label: "Рубин", dot: "bg-rose-500" },
  { id: "slate", label: "Графит", dot: "bg-slate-600" },
];

// Виджеты пульта дня с описаниями (ключи — поля VisibleWidgets).
const WIDGET_LABELS: { key: keyof VisibleWidgets; label: string; desc: string }[] = [
  { key: "dayTimer", label: "Таймер смены", desc: "Основной прогресс смены и кнопки" },
  { key: "xpBars", label: "Полоски XP", desc: "Шкалы нормы, пропусков и квот" },
  { key: "predictor", label: "Предсказатель провала", desc: "Предупреждения о риске срыва нормы" },
  { key: "ladder", label: "Лестница доработки", desc: "Ступени смягчения штрафа и смена люфта" },
  { key: "unusefulSites", label: "Неполезные сайты/приложения", desc: "Списание времени и разбивка по сайтам/приложениям" },
  { key: "xpHistory", label: "История XP за год", desc: "График вердиктов и амнистий на пульте дня" },
  { key: "calendarCycle", label: "Сводка цикла и года", desc: "Текущий цикл и счётчик отработанных дней" },
  { key: "activityTop", label: "Топ приложений и доменов", desc: "Собранная активность за день" },
  { key: "recentEvents", label: "Лента событий Пульса", desc: "Живой поток записей pulse.jsonl" },
];

// Тумблеры уведомлений (ключи — поля UiPrefs.notifications).
const NOTIF_TOGGLES: {
  key: keyof UiPrefs["notifications"];
  label: string;
  desc: string;
}[] = [
  { key: "enabled", label: "Глобальный переключатель уведомлений", desc: "Включает или глушит все сигналы интерфейса и агента" },
  { key: "desktopNotify", label: "Системные уведомления ОС", desc: "notify-send и всплывающие баннеры рабочего стола" },
  { key: "soundEnabled", label: "Звуковой сигнал", desc: "Звуковое сопровождение при критических событиях" },
  { key: "presenceCheckAlert", label: "Проверка присутствия («Ты здесь?»)", desc: "Оповещение при срабатывании тишины или внезапной проверки" },
  { key: "predictRiskAlert", label: "Предсказание риска провала", desc: "Предупреждение при запасе меньше порога" },
  { key: "predictDoomAlert", label: "Критическое предупреждение (норма не закрывается)", desc: "Когда норму уже не закрыть до полуночи" },
  { key: "soundMuteAlert", label: "Блокировка звука ОС", desc: "Уведомлять при наложении санкции на звук" },
  { key: "eveningVerdictAlert", label: "Вечерний вердикт дня", desc: "Показ результата при закрытии смены" },
  { key: "telemetryWarnAlert", label: "Предупреждения телеметрии", desc: "Сигналы при потере связи с агентом или ActivityWatch" },
];

export function VisualSettingsView({
  uiPrefs,
  busy,
  onSavePrefs,
  onSendTestNotification,
}: VisualSettingsViewProps) {
  const accent = getAccentClasses(uiPrefs.accentColor);
  // Локальный черновик подписей; на сервер — кнопкой «Применить подписи».
  const [labels, setLabels] = useState(uiPrefs.customLabels);
  const fontScale = uiPrefs.fontScale || "normal";

  // v1.8.0-ревью: uiPrefs.customLabels — новый объект на каждом опросе;
  // зависимость по подписи значений, иначе поле сбрасывалось каждые 5 с.
  const labelsSig = JSON.stringify(uiPrefs.customLabels);
  useEffect(() => {
    setLabels(uiPrefs.customLabels);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [labelsSig]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div>
          <h2 className="font-display text-lg font-bold text-slate-900 dark:text-slate-100">
            Визуальная настройка и уведомления
          </h2>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
            Все визуальные параметры, размер шрифта, подписи, виджеты и уведомления сохраняются мгновенно.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={onSendTestNotification}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-[13px] font-semibold ${accent.button}`}
          >
            <BellRing className="h-4 w-4" />
            Тест уведомления
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onSavePrefs({ reset: true })}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3.5 py-2 text-[13px] font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <RotateCcw className="h-4 w-4" />
            Сбросить всё
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <Palette className="h-4 w-4" />
            <span>Оформление и читаемость</span>
          </div>

          <div className="mt-4 space-y-5">
            <div>
              <div className="text-sm font-medium text-slate-800 dark:text-slate-200">
                Тема интерфейса
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2">
                {(["light", "dark"] as ThemeMode[]).map((t) => (
                  <button
                    key={t}
                    type="button"
                    onClick={() => onSavePrefs({ theme: t })}
                    className={`rounded-lg border px-3 py-2.5 text-sm font-semibold transition-colors ${
                      uiPrefs.theme === t
                        ? `border-transparent ${accent.button}`
                        : "border-slate-200 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
                    }`}
                  >
                    {t === "light" ? "Светлая" : "Тёмная"}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="text-sm font-medium text-slate-800 dark:text-slate-200">
                Размер шрифта
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2">
                {([
                  { id: "normal" as FontScale, label: "Обычный (16px)" },
                  { id: "large" as FontScale, label: "Крупный (18px)" },
                ]).map((fs) => (
                  <button
                    key={fs.id}
                    type="button"
                    onClick={() => onSavePrefs({ fontScale: fs.id })}
                    className={`rounded-lg border px-3 py-2.5 text-sm font-semibold transition-colors ${
                      fontScale === fs.id
                        ? `border-transparent ${accent.button}`
                        : "border-slate-200 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
                    }`}
                  >
                    {fs.label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="text-sm font-medium text-slate-800 dark:text-slate-200">
                Цветовой акцент
              </div>
              <div className="mt-2 flex flex-wrap gap-2">
                {ACCENT_OPTIONS.map((a) => (
                  <button
                    key={a.id}
                    type="button"
                    onClick={() => onSavePrefs({ accentColor: a.id })}
                    className={`inline-flex items-center gap-2 rounded-lg border px-3 py-2 text-[13px] font-medium ${
                      uiPrefs.accentColor === a.id
                        ? "border-slate-900 bg-slate-100 text-slate-900 dark:border-slate-200 dark:bg-slate-800 dark:text-white"
                        : "border-slate-200 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                    }`}
                  >
                    <span className={`h-3 w-3 rounded-full ${a.dot}`} />
                    {a.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
                Плотность карточек
                <select
                  value={uiPrefs.density}
                  onChange={(e) =>
                    onSavePrefs({ density: e.target.value as DensityMode })
                  }
                  className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                >
                  <option value="comfortable">Стандартная</option>
                  <option value="compact">Компактная</option>
                </select>
              </label>

              <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
                Формат времени
                <select
                  value={uiPrefs.timeFormat}
                  onChange={(e) =>
                    onSavePrefs({ timeFormat: e.target.value as TimeFormatMode })
                  }
                  className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                >
                  <option value="human">Читаемый (2ч 18м)</option>
                  <option value="hhmm">Таймер (02:18:00)</option>
                  <option value="minutes">Только минуты (138 мин)</option>
                </select>
              </label>

              <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
                Отображение шкал XP
                <select
                  value={uiPrefs.xpDisplayMode}
                  onChange={(e) =>
                    onSavePrefs({
                      xpDisplayMode: e.target.value as XpDisplayMode,
                    })
                  }
                  className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                >
                  <option value="both">Полосы + числа</option>
                  <option value="bars">Только полосы</option>
                  <option value="numeric">Только числа</option>
                </select>
              </label>

              <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
                Частота автообновления
                <select
                  value={String(uiPrefs.refreshIntervalSec)}
                  onChange={(e) =>
                    onSavePrefs({
                      refreshIntervalSec: Number(
                        e.target.value,
                      ) as RefreshIntervalSec,
                    })
                  }
                  className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                >
                  <option value="5">Каждые 5 секунд</option>
                  <option value="10">Каждые 10 секунд</option>
                  <option value="30">Каждые 30 секунд</option>
                  <option value="60">Каждую минуту</option>
                </select>
              </label>
            </div>

            <div className="flex items-center justify-between rounded-lg border border-slate-200 px-4 py-3 text-sm dark:border-slate-800">
              <span className="font-medium text-slate-800 dark:text-slate-200">
                Показывать секунды в таймерах
              </span>
              <button
                type="button"
                role="switch"
                aria-checked={uiPrefs.showSeconds}
                aria-label="Показывать секунды в таймерах"
                onClick={() => onSavePrefs({ showSeconds: !uiPrefs.showSeconds })}
                className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                  uiPrefs.showSeconds ? accent.bar : "bg-slate-300 dark:bg-slate-700"
                }`}
              >
                <span
                  className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                    uiPrefs.showSeconds ? "translate-x-6" : "translate-x-1"
                  }`}
                />
              </button>
            </div>

            <div className="space-y-3 border-t border-slate-100 pt-4 dark:border-slate-800">
              <div className="text-sm font-semibold text-slate-800 dark:text-slate-200">
                Пользовательские подписи интерфейса
              </div>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                <input
                  type="text"
                  aria-label="Название в шапке"
                  value={labels.appTitle}
                  onChange={(e) =>
                    setLabels({ ...labels, appTitle: e.target.value })
                  }
                  placeholder="Заголовок"
                  className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                />
                <input
                  type="text"
                  aria-label="Подпись режима работы"
                  value={labels.workLabel}
                  onChange={(e) =>
                    setLabels({ ...labels, workLabel: e.target.value })
                  }
                  placeholder="Работа"
                  className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                />
                <input
                  type="text"
                  aria-label="Подпись режима перерыва"
                  value={labels.breakLabel}
                  onChange={(e) =>
                    setLabels({ ...labels, breakLabel: e.target.value })
                  }
                  placeholder="Перерыв"
                  className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                />
              </div>
              <button
                type="button"
                disabled={busy}
                onClick={() => onSavePrefs({ customLabels: labels })}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3.5 py-2 text-[13px] font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
              >
                <Save className="h-4 w-4" />
                Применить подписи
              </button>
            </div>
          </div>
        </section>

        <div className="space-y-5">
          <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              <Eye className="h-4 w-4" />
              <span>Видимость виджетов пульта</span>
            </div>
            <div className="mt-3 divide-y divide-slate-100 dark:divide-slate-800">
              {WIDGET_LABELS.map((w) => {
                const checked = Boolean(uiPrefs.visibleWidgets[w.key]);
                return (
                  <div
                    key={w.key}
                    className="flex items-center justify-between gap-3 py-3"
                  >
                    <div>
                      <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                        {w.label}
                      </div>
                      <div className="text-[13px] text-slate-600 dark:text-slate-400">
                        {w.desc}
                      </div>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={checked}
                      aria-label={w.label}
                      onClick={() =>
                        onSavePrefs({
                          visibleWidgets: {
                            ...uiPrefs.visibleWidgets,
                            [w.key]: !checked,
                          },
                        })
                      }
                      className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                        checked ? accent.bar : "bg-slate-300 dark:bg-slate-700"
                      }`}
                    >
                      <span
                        className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                          checked ? "translate-x-6" : "translate-x-1"
                        }`}
                      />
                    </button>
                  </div>
                );
              })}
            </div>
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Переключатели уведомлений
              </span>
              {/* v1.8.0: автоскрытия больше НЕТ — уведомления закрываются
                  только вручную (решение владельца); длительность удалена */}
              <span className="text-[13px] font-medium text-slate-500 dark:text-slate-400">
                без автоскрытия — только вручную
              </span>
            </div>

            <div className="mt-3 divide-y divide-slate-100 dark:divide-slate-800">
              {NOTIF_TOGGLES.map((nt) => {
                const checked = Boolean(uiPrefs.notifications[nt.key]);
                return (
                  <div
                    key={nt.key}
                    className="flex items-center justify-between gap-3 py-3"
                  >
                    <div>
                      <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                        {nt.label}
                      </div>
                      <div className="text-[13px] text-slate-600 dark:text-slate-400">
                        {nt.desc}
                      </div>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={checked}
                      aria-label={nt.label}
                      onClick={() =>
                        onSavePrefs({
                          notifications: {
                            ...uiPrefs.notifications,
                            [nt.key]: !checked,
                          },
                        })
                      }
                      className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                        checked ? accent.bar : "bg-slate-300 dark:bg-slate-700"
                      }`}
                    >
                      <span
                        className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                          checked ? "translate-x-6" : "translate-x-1"
                        }`}
                      />
                    </button>
                  </div>
                );
              })}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
