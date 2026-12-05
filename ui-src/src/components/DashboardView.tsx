// Экран «Пульт дня»: статусные плашки (os_lockdown, скачки часов, штрафной
// день, звук, отпуск, предсказатель, отложенный финал), таймер смены с
// кнопками, XP-полоски, лестница доработки и люфт, неполезные сайты,
// сводка цикла, XP-график за год, телеметрия и лента событий Пульса.
// Живые таймеры — из liveStatus (App применяет applyLiveTick каждый тик);
// история XP подтягивается отдельно (api.getXpHistory, раз в минуту).
// При пустом year_start вместо пульта — форма инициализации года.
import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Clock,
  Flame,
  Lock,
  Pause,
  Plane,
  Play,
  ShieldAlert,
  Square,
  Terminal,
  VolumeX,
} from "lucide-react";
import type { Snapshot, XpHistoryPayload } from "../types/hranitel.ts";
import { api } from "../api/client.ts";
import {
  calcLadderStatus,
  dayStateTitle,
  formatDuration,
  formatPulseEvent,
  formatShortClock,
  formatXp,
  getAccentClasses,
} from "../utils/formatters.ts";
import { useLiveStatus } from "../utils/useLiveStatus.ts";

interface DashboardViewProps {
  snapshot: Snapshot;
  busy: boolean;
  onPulseAction: (cmd: string, extra?: Record<string, unknown>) => void;
  onInitYear: (payload: {
    year_start: string;
    work_days: number;
    rest_days: number;
    loss_budget_minutes: number;
    windows_archive_dir?: string;
  }) => void;
  onOpenVisualSettings: () => void;
}

// v1.8.0: пульт дня. Чистка по ТЗ п.6: отладочные кнопки («Проверка
// тишины», «Внезапная проверка», биты видео, agent_seen) убраны —
// для тестов они остались доступны через API. Зачёт смены — ЧИСТАЯ
// работа (минус неполезные сайты); терминология — «смена».
export function DashboardView({
  snapshot,
  busy,
  onPulseAction,
  onInitYear,
  onOpenVisualSettings,
}: DashboardViewProps) {
  const { uiPrefs, rules, todayReport, logs } = snapshot;
  // Живые секунды — локальный тик (v1.14.6): пульт обновляется плавно,
  // а остальные экраны больше не перерисовываются каждую секунду.
  const status = useLiveStatus(snapshot.status);
  const accent = getAccentClasses(uiPrefs.accentColor);
  const wv = uiPrefs.visibleWidgets;
  const compact = uiPrefs.density === "compact";
  const pad = compact ? "p-4" : "p-5";
  const gap = compact ? "gap-3.5" : "gap-5";

  // Черновик люфта потерь (уходит кнопкой «Задать» → set_budget).
  const [budgetDraft, setBudgetDraft] = useState(
    String(status.loss_budget_minutes ?? 30),
  );
  // Форма инициализации учебного года (видна, пока year_start пуст).
  const [initForm, setInitForm] = useState({
    year_start: status.date,
    work_days: "4",
    rest_days: "1",
    loss_budget_minutes: "30",
    windows_archive_dir: "",
  });
  // Годовая история XP для графика (заполняется эффектом ниже).
  const [xpHistory, setXpHistory] = useState<XpHistoryPayload | null>(null);

  // Сервер подтвердил новый люфт — подтягиваем черновик.
  useEffect(() => {
    setBudgetDraft(String(status.loss_budget_minutes ?? 30));
  }, [status.loss_budget_minutes]);

  // годовая история XP (график): обновляем раз в минуту — вердикты
  // меняются в конце дня, чаще не нужно
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const h = await api.getXpHistory();
        if (alive) setXpHistory(h);
      } catch {
        /* без истории график просто не рисуется */
      }
    };
    load();
    const t = window.setInterval(load, 60_000);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, []);

  // v1.8.0: зачёт — ЧИСТАЯ работа: total − неполезное
  const unusefulS = status.unuseful?.s ?? 0;
  const cleanWorkS = status.unuseful?.clean_work_s ?? status.work_s ?? 0;
  const workPct = Math.min(
    100,
    Math.round((cleanWorkS / Math.max(1, status.norm_s)) * 100),
  );
  const lossPct = status.loss_budget_s
    ? Math.min(100, Math.round((status.loss_s / status.loss_budget_s) * 100))
    : status.loss_s > 0
      ? 100
      : 0;
  const xpNorm = formatXp(status.xp_norm, status.xp_norm_start);
  const xpSkip = formatXp(status.xp_skip, status.xp_skip_start);
  const ladder = calcLadderStatus(
    cleanWorkS,
    status.norm_s,
    rules.computed.ladder,
  );

  const todayMetrics = todayReport?.metrics;
  const topApps = (todayMetrics?.top_apps || []).slice(0, 5);
  const topDomains = (todayMetrics?.top_domains || []).slice(0, 5);
  const unusefulHosts = Object.entries(status.unuseful?.hosts || {}).sort(
    (a, b) => b[1] - a[1],
  );
  const afkLossS = status.loss_reasons?.afk || 0;
  const captchaLossS = status.loss_reasons?.captcha || 0;
  // v1.14.4 (баг-репорт №5): неполезное время теперь ЕСТ люфт —
  // показываем его в разбивке потерь рядом с тишиной и проверками
  const unusefulLossS = status.loss_reasons?.unuseful || 0;

  const closeShift = () => {
    // «Закончить смену» всегда спрашивает подтверждение (допущение 9)
    if (
      window.confirm(
        "Закончить смену?\nПосле закрытия вечерний вердикт сформируется автоматически.",
      )
    ) {
      onPulseAction("close_day");
    }
  };

  // Первый запуск: год не инициализирован — показываем только форму.
  if (!status.year_start) {
    return (
      <div className="mx-auto max-w-2xl rounded-xl border border-slate-200 bg-white p-6 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="font-display text-lg font-bold text-slate-900 dark:text-slate-100">
          Первый запуск: инициализация учебного года
        </h2>
        <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-300">
          Задайте дату старта, цикл рабочих и выходных дней и стартовый люфт
          потерь. Инициализация из Web UI и из терминала{" "}
          <span className="font-mono-num">hranitel init</span> пишет одно и
          то же состояние.
        </p>
        <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className="block text-sm font-medium text-slate-800 dark:text-slate-200">
            Дата старта
            <input
              type="date"
              value={initForm.year_start}
              onChange={(e) =>
                setInitForm({ ...initForm, year_start: e.target.value })
              }
              className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
          <label className="block text-sm font-medium text-slate-800 dark:text-slate-200">
            Люфт потерь (мин, 1–60)
            <input
              type="number"
              min={1}
              max={60}
              value={initForm.loss_budget_minutes}
              onChange={(e) =>
                setInitForm({
                  ...initForm,
                  loss_budget_minutes: e.target.value,
                })
              }
              className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
          <label className="block text-sm font-medium text-slate-800 dark:text-slate-200">
            Рабочих дней в цикле
            <input
              type="number"
              min={1}
              max={14}
              value={initForm.work_days}
              onChange={(e) =>
                setInitForm({ ...initForm, work_days: e.target.value })
              }
              className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
          <label className="block text-sm font-medium text-slate-800 dark:text-slate-200">
            Выходных дней в цикле
            <input
              type="number"
              min={0}
              max={14}
              value={initForm.rest_days}
              onChange={(e) =>
                setInitForm({ ...initForm, rest_days: e.target.value })
              }
              className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
          <label className="block text-sm font-medium text-slate-800 sm:col-span-2 dark:text-slate-200">
            Куда писать архив года (раздел Windows; необязательно)
            <input
              type="text"
              placeholder="/mnt/windows/Windows/Учёба/Год-1"
              value={initForm.windows_archive_dir}
              onChange={(e) =>
                setInitForm({
                  ...initForm,
                  windows_archive_dir: e.target.value,
                })
              }
              className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono-num text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
        </div>
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            onInitYear({
              year_start: initForm.year_start,
              work_days: Number(initForm.work_days),
              rest_days: Number(initForm.rest_days),
              loss_budget_minutes: Number(initForm.loss_budget_minutes),
              windows_archive_dir: initForm.windows_archive_dir || undefined,
            })
          }
          className={`mt-5 rounded-lg px-4 py-2.5 text-sm font-semibold ${accent.button}`}
        >
          Запустить учебный год
        </button>
      </div>
    );
  }

  return (
    <div className={`space-y-${compact ? "4" : "5"}`}>
      {/* Режим ограничений ОС (финал года или санкция) */}
      {status.os_lockdown && (
        <div className="flex items-start gap-3 rounded-xl border border-rose-400 bg-rose-50 p-4 text-rose-950 dark:border-rose-700 dark:bg-rose-950/50 dark:text-rose-100">
          <Lock className="mt-0.5 h-5 w-5 shrink-0" />
          <div>
            <div className="font-display text-sm font-bold">
              Режим ограничений ОС активен (os_lockdown)
            </div>
            <p className="mt-1 text-[13px]">
              {status.lockdown_reason || "Финал года или санкция перевели систему в режим ограничений."}
            </p>
          </div>
        </div>
      )}

      {/* Скачки системных часов — красный флаг целостности времени */}
      {status.clock_jumps && status.clock_jumps.length > 0 && (
        <div className="flex items-start gap-3 rounded-xl border border-rose-400 bg-rose-50 p-4 text-rose-950 dark:border-rose-700 dark:bg-rose-950/50 dark:text-rose-100">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0" />
          <div>
            <div className="font-display text-sm font-bold">
              Обнаружен скачок системного времени ({status.clock_jumps.length})
            </div>
            <p className="mt-1 text-[13px]">
              Расхождение монотонных и настенных часов зафиксировано как красный флаг. Такой день оценивается строго без смягчения по лестнице.
            </p>
          </div>
        </div>
      )}

      {/* v1.14.6 (баг-лист №4): агент молчит во время работы — работа
          не подтверждается. Раньше пульт показывал растущий таймер, а
          первое событие (перерыв/закрытие) обнуляло его: теперь честный
          баннер вместо «сброса». */}
      {status.state === "work" && status.agent_alive === false && !status.away_work && (
        <div className="flex items-start gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-amber-950 dark:border-amber-700 dark:bg-amber-950/50 dark:text-amber-100">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" />
          <div>
            <div className="font-display text-sm font-bold">
              Агент сеанса не работает — работа не подтверждается
            </div>
            <p className="mt-1 text-[13px]">
              Сердцебиения агента не поступают, поэтому таймер работы стоит,
              а время уходит в «Неподтверждённую работу». После установки
              Хранителя перезайди в сеанс WSL или выполни от имени ученика:{" "}
              <code className="font-mono-num">systemctl --user restart hranitel-agent</code>
              . Диагностика:{" "}
              <code className="font-mono-num">journalctl --user -u hranitel-agent -e</code>.
            </p>
          </div>
        </div>
      )}

      {/* Карточки состояния: штрафной день / беззвукие / отпуск */}
      {(status.penalty_day || status.sound_active || status.vacation_active) && (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {status.penalty_day && (
            <div className="flex items-start gap-2.5 rounded-xl border border-rose-300 bg-rose-50/90 p-3.5 text-rose-950 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-100">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="text-[13px]">
                <div className="font-bold">Штрафной день</div>
                <div className="mt-0.5">
                  Люфт потерь равен 0, проверки чаще
                  {status.penalty_for_date ? ` (за ${status.penalty_for_date})` : ""}.
                </div>
              </div>
            </div>
          )}
          {status.sound_active && (
            <div className="flex items-start gap-2.5 rounded-xl border border-amber-300 bg-amber-50/90 p-3.5 text-amber-950 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-100">
              <VolumeX className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="text-[13px]">
                <div className="font-bold">
                  Звук ОС выключен ({formatDuration(status.sound_off, uiPrefs.timeFormat, uiPrefs.showSeconds)})
                </div>
                <div className="mt-0.5">
                  {status.sound_off_reason || "Активна временная санкция на аудиовыход."}
                </div>
              </div>
            </div>
          )}
          {status.vacation_active && (
            <div className="flex items-start gap-2.5 rounded-xl border border-blue-300 bg-blue-50/90 p-3.5 text-blue-950 dark:border-blue-800 dark:bg-blue-950/40 dark:text-blue-100">
              <Plane className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="text-[13px]">
                <div className="font-bold">Режим отпуска</div>
                <div className="mt-0.5">
                  {status.vacation_from ? `С ${status.vacation_from} ` : ""}
                  по {status.vacation_until || "—"}. Таймеры санкций заморожены.
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Предсказатель: риск провала нормы или «норму не закрыть» */}
      {wv.predictor && status.predict && (
        <div
          className={`flex items-start gap-3 rounded-xl border p-4 ${
            status.predict.level === "risk"
              ? "border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-700/70 dark:bg-amber-950/40 dark:text-amber-100"
              : "border-rose-300 bg-rose-50 text-rose-950 dark:border-rose-700/70 dark:bg-rose-950/40 dark:text-rose-100"
          }`}
        >
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" />
          <div className="min-w-0">
            <div className="text-sm font-bold">
              {status.predict.level === "risk"
                ? "Риск провала нормы"
                : status.predict.level === "late_start"
                  ? "Поздний старт: норма уже не помещается"
                  : "Норму не закрыть — доработка снизит штраф"}
            </div>
            <p className="mt-1 text-[13px] opacity-95">
              {status.predict.message}
            </p>
          </div>
        </div>
      )}

      {/* Финал оболочки отложен открытым окном апелляции */}
      {status.wipe_hold && (
        <div className="rounded-xl border border-rose-400 bg-rose-50 p-4 text-rose-950 dark:border-rose-700 dark:bg-rose-950/50 dark:text-rose-100">
          <div className="font-display text-sm font-bold">
            ФИНАЛ ОТЛОЖЕН: открыто окно апелляции
          </div>
          <p className="mt-1 text-[13px]">
            Истекает: {status.wipe_hold.expires || "скоро"}. Подайте апелляцию во вкладке «Журнал и апелляции».
          </p>
        </div>
      )}

      <div className={`grid grid-cols-1 lg:grid-cols-3 ${gap}`}>
        {/* Таймер смены: чистая работа, потери/люфт, кнопки по state */}
        {wv.dayTimer && (
          <section
            className={`rounded-xl border border-slate-200 bg-white lg:col-span-2 dark:border-slate-800 dark:bg-slate-900 ${pad}`}
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  Таймер смены · {status.cycle}
                </div>
                <div className="mt-1.5 flex flex-wrap items-baseline gap-3">
                  <span className="font-display text-3xl font-bold tracking-tight text-slate-900 tabular-nums sm:text-4xl dark:text-slate-100">
                    {formatDuration(
                      cleanWorkS,
                      uiPrefs.timeFormat,
                      uiPrefs.showSeconds,
                    )}
                  </span>
                  <span className="font-mono-num text-sm text-slate-600 dark:text-slate-300">
                    чистыми из {formatDuration(status.norm_s, uiPrefs.timeFormat, false)} ({workPct}%)
                  </span>
                </div>
                {(unusefulS >= 5 || status.unuseful?.active) && (
                  <div className="mt-1 text-[13px] font-medium text-rose-700 dark:text-rose-400">
                    Списано на неполезных сайтах/приложениях:{" "}
                    {formatDuration(unusefulS, uiPrefs.timeFormat, true)} (всего
                    на таймере {formatDuration(status.work_s, uiPrefs.timeFormat, false)})
                  </div>
                )}
              </div>
              <div className="shrink-0 sm:text-right">
                <div className="text-sm font-bold text-slate-900 dark:text-slate-100">
                  {dayStateTitle(
                    status.state,
                    uiPrefs.customLabels.workLabel,
                    uiPrefs.customLabels.breakLabel,
                  )}
                </div>
                <div className="mt-0.5 font-mono-num text-[13px] text-slate-600 dark:text-slate-300">
                  Перерыв:{" "}
                  {formatDuration(
                    status.break_s,
                    uiPrefs.timeFormat,
                    status.state === "break" && uiPrefs.showSeconds,
                  )}
                </div>
                {status.afk_active && (
                  <div className="mt-1 text-[13px] font-semibold text-amber-700 dark:text-amber-400">
                    Идёт простой (тишина без подтверждения)
                  </div>
                )}
              </div>
            </div>

            <div className="mt-4 h-3 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
              <div
                className={`h-full transition-all duration-500 ${accent.bar}`}
                style={{ width: `${workPct}%` }}
              />
            </div>

            <div className="mt-4 grid grid-cols-2 gap-4 border-t border-slate-100 pt-4 sm:grid-cols-4 dark:border-slate-800">
              <div>
                <div className="text-[13px] text-slate-600 dark:text-slate-400">
                  Потери / люфт
                </div>
                <div className="mt-0.5 font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                  {formatDuration(status.loss_s, uiPrefs.timeFormat, false)} /{" "}
                  {formatDuration(status.loss_budget_s, uiPrefs.timeFormat, false)}
                </div>
                <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                  <div
                    className={`h-full ${lossPct > 90 ? "bg-rose-500" : "bg-amber-500"}`}
                    style={{ width: `${lossPct}%` }}
                  />
                </div>
                {(afkLossS > 0 || captchaLossS > 0 || unusefulLossS > 0) && (
                  <div className="mt-1 font-mono-num text-xs text-slate-500 dark:text-slate-400">
                    Тишина: {formatDuration(afkLossS, uiPrefs.timeFormat, false)} · Проверки:{" "}
                    {formatDuration(captchaLossS, uiPrefs.timeFormat, false)}
                    {unusefulLossS > 0 && (
                      <> · Неполезное: {formatDuration(unusefulLossS, uiPrefs.timeFormat, false)}</>
                    )}
                  </div>
                )}
              </div>
              <div>
                <div className="text-[13px] text-slate-600 dark:text-slate-400">
                  Неподтвержд. работа
                </div>
                <div className="mt-0.5 font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                  {formatDuration(status.unverified_s, uiPrefs.timeFormat, false)}
                </div>
              </div>
              <div>
                <div className="text-[13px] text-slate-600 dark:text-slate-400">
                  Неполезные сайты/приложения
                </div>
                <div className="mt-0.5 font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                  {unusefulS >= 5
                    ? formatDuration(unusefulS, uiPrefs.timeFormat, true)
                    : "—"}
                </div>
              </div>
              <div>
                <div className="text-[13px] text-slate-600 dark:text-slate-400">
                  Проверки за день
                </div>
                <div className="mt-0.5 font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                  {status.captcha?.shown_count ?? 0} шт.
                </div>
              </div>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4 dark:border-slate-800">
              {status.state === "none" && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onPulseAction("start_day")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-[13px] font-semibold ${accent.button}`}
                >
                  <Play className="h-4 w-4" />
                  Начать смену
                </button>
              )}
              {status.state === "work" && (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onPulseAction("break")}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-[13px] font-semibold text-slate-800 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
                  >
                    <Pause className="h-4 w-4" />
                    Перерыв
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={closeShift}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-[13px] font-semibold text-white hover:bg-slate-800 dark:bg-slate-100 dark:text-slate-900"
                  >
                    <Square className="h-4 w-4" />
                    Закончить смену
                  </button>
                </>
              )}
              {status.state === "break" && (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onPulseAction("back")}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-[13px] font-semibold ${accent.button}`}
                  >
                    <Play className="h-4 w-4" />
                    Вернуться к работе
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={closeShift}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3.5 py-2 text-[13px] font-semibold text-slate-800 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-100 dark:hover:bg-slate-800"
                  >
                    <Square className="h-4 w-4" />
                    Закончить смену
                  </button>
                </>
              )}
              {status.state === "closed" && (
                <span className="text-sm font-medium text-emerald-700 dark:text-emerald-400">
                  Смена на {status.date} завершена и отправлена на оценку.
                </span>
              )}
            </div>
          </section>
        )}

        {/* XP нормы и пропусков + строгий режим, квота, отпуск */}
        {wv.xpBars && (
          <section
            className={`rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 ${pad}`}
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Полоски XP и дисциплина
              </span>
              <Flame className={`h-4 w-4 ${accent.text}`} />
            </div>

            <div className="mt-4 space-y-4">
              <div>
                <div className="flex items-center justify-between text-[13px]">
                  <span className="font-medium text-slate-800 dark:text-slate-200">
                    XP нормы (провалов: {status.fails_year})
                  </span>
                  {uiPrefs.xpDisplayMode !== "bars" && (
                    <span className="font-mono-num font-bold text-slate-900 dark:text-slate-100">
                      {xpNorm.label}
                    </span>
                  )}
                </div>
                {uiPrefs.xpDisplayMode !== "numeric" && (
                  <div className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                    <div
                      className={`h-full ${accent.bar}`}
                      style={{ width: `${xpNorm.percent}%` }}
                    />
                  </div>
                )}
              </div>

              <div>
                <div className="flex items-center justify-between text-[13px]">
                  <span className="font-medium text-slate-800 dark:text-slate-200">
                    XP пропусков (пропусков: {status.skips_year})
                  </span>
                  {uiPrefs.xpDisplayMode !== "bars" && (
                    <span className="font-mono-num font-bold text-slate-900 dark:text-slate-100">
                      {xpSkip.label}
                    </span>
                  )}
                </div>
                {uiPrefs.xpDisplayMode !== "numeric" && (
                  <div className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                    <div
                      className="h-full bg-blue-600 dark:bg-blue-500"
                      style={{ width: `${xpSkip.percent}%` }}
                    />
                  </div>
                )}
              </div>

              <div className="space-y-2 border-t border-slate-100 pt-3.5 text-[13px] dark:border-slate-800">
                <div className="flex justify-between text-slate-600 dark:text-slate-300">
                  <span>Строгий режим</span>
                  <span className="font-mono-num font-semibold text-slate-900 dark:text-slate-100">
                    {status.strict_left > 0
                      ? `${status.strict_left} раб. дн.`
                      : "пройден"}
                  </span>
                </div>
                <div className="flex justify-between text-slate-600 dark:text-slate-300">
                  <span>Квота апелляций</span>
                  <span className="font-mono-num font-semibold text-slate-900 dark:text-slate-100">
                    {status.appeals_quota - status.appeals_used} из{" "}
                    {status.appeals_quota}
                  </span>
                </div>
                <div className="flex justify-between text-slate-600 dark:text-slate-300">
                  <span>Отпускной баланс</span>
                  <span className="font-mono-num font-semibold text-slate-900 dark:text-slate-100">
                    {status.vacation_balance} дн.
                  </span>
                </div>
              </div>
            </div>
          </section>
        )}
      </div>

      <div className={`grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 ${gap}`}>
        {/* Лестница доработки и смена люфта (вступит в силу через 24 ч) */}
        {wv.ladder && (
          <section
            className={`rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 ${pad}`}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Лестница доработки и люфт
              </h3>
              <Clock className="h-4 w-4 text-slate-400" />
            </div>
            <p className="mt-2.5 text-sm font-bold text-slate-900 dark:text-slate-100">
              {ladder.tierLabel}
            </p>
            {ladder.nextHours !== null && (
              <p className="mt-1 text-[13px] text-slate-600 dark:text-slate-300">
                До {ladder.nextHours}ч ({ladder.nextPenaltyPct}% штрафа): осталось{" "}
                <span className="font-mono-num font-semibold text-slate-900 dark:text-slate-100">
                  {formatDuration(
                    Math.max(0, ladder.nextHours * 3600 - cleanWorkS),
                    uiPrefs.timeFormat,
                    false,
                  )}
                </span>
              </p>
            )}

            <div className="mt-4 border-t border-slate-100 pt-3.5 dark:border-slate-800">
              <div className="flex items-center justify-between gap-2">
                <label className="text-[13px] text-slate-700 dark:text-slate-300">
                  Смена люфта (через 24 ч, 1–60м)
                </label>
                <div className="flex items-center gap-1.5">
                  <input
                    type="number"
                    min={1}
                    max={60}
                    value={budgetDraft}
                    onChange={(e) => setBudgetDraft(e.target.value)}
                    className="font-mono-num w-18 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                  />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      onPulseAction("set_budget", { minutes: budgetDraft })
                    }
                    className="rounded-md border border-slate-300 px-3 py-1.5 text-[13px] font-medium text-slate-800 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
                  >
                    Задать
                  </button>
                </div>
              </div>
              {status.loss_budget_pending && (
                <div className="mt-2 text-[13px] font-medium text-amber-700 dark:text-amber-400">
                  Ожидает: {status.loss_budget_pending.value} мин (с{" "}
                  {formatShortClock(status.loss_budget_pending.effective_at)})
                </div>
              )}
            </div>
          </section>
        )}

        {/* Списание на неполезных сайтах (по меткам капчи) */}
        {wv.unusefulSites && (
          <section
            className={`rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 ${pad}`}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Неполезные сайты/приложения (списание)
              </h3>
              <AlertTriangle className="h-4 w-4 text-slate-400" />
            </div>
            <p className="mt-2 text-[13px] text-slate-600 dark:text-slate-300">
              Время на сайтах, размеченных «не полезным», вычитается из
              зачёта смены, пока вкладка видима и смена идёт, и с v1.14.4
              ест люфт потерь («Потери / люфт» растут). Метки ставит
              капча в браузере; смотреть и менять — вкладка «Журнал».
            </p>
            {unusefulHosts.length === 0 ? (
              <p className="mt-3 text-sm font-medium text-emerald-700 dark:text-emerald-400">
                Сегодня неполезного времени нет. Если вы сейчас на
                неполезном сайте — плашка появится без перезагрузки
                страницы (обновление меток каждые 30 с, v1.14.4).
              </p>
            ) : (
              <div className="mt-3 space-y-1.5">
                {unusefulHosts.map(([h, s]) => (
                  <div key={h} className="flex justify-between font-mono-num text-[13px]">
                    <span className="truncate text-slate-700 dark:text-slate-300">{h}</span>
                    <span className="font-semibold text-rose-700 dark:text-rose-400">
                      −{formatDuration(s, uiPrefs.timeFormat, false)}
                    </span>
                  </div>
                ))}
                <div className="flex justify-between border-t border-slate-100 pt-2 font-mono-num text-[13px] font-bold dark:border-slate-800">
                  <span>Итого списано</span>
                  <span className="text-rose-700 dark:text-rose-400">
                    −{formatDuration(unusefulS, uiPrefs.timeFormat, false)}
                  </span>
                </div>
              </div>
            )}
          </section>
        )}

        {/* Сводка цикла и года: день, отработано, график, кулдаун */}
        {wv.calendarCycle && (
          <section
            className={`rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 ${pad}`}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                График и год
              </h3>
              <button
                type="button"
                onClick={onOpenVisualSettings}
                className="text-[13px] font-medium text-slate-600 underline-offset-2 hover:underline dark:text-slate-300"
              >
                Настроить виджеты
              </button>
            </div>
            <div className="mt-3 grid grid-cols-2 gap-3.5 text-[13px]">
              <div>
                <div className="text-slate-600 dark:text-slate-400">День года</div>
                <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                  {status.year_day ?? 0} / {status.year_total}
                </div>
              </div>
              <div>
                <div className="text-slate-600 dark:text-slate-400">Отработано</div>
                <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                  {status.worked_days_total} дн.
                </div>
              </div>
              <div>
                <div className="text-slate-600 dark:text-slate-400">Текущий цикл</div>
                <div className="font-mono-num font-bold text-slate-900 dark:text-slate-100">
                  {status.schedule[0]}+{status.schedule[1]}
                </div>
              </div>
              <div>
                <div className="text-slate-600 dark:text-slate-400">Смена графика</div>
                <div className="font-mono-num font-bold text-slate-900 dark:text-slate-100">
                  {status.schedule_change_allowed
                    ? "Доступна"
                    : `${status.work_days_on_schedule}/${status.schedule_cooldown_workdays} дн.`}
                </div>
              </div>
            </div>
          </section>
        )}
      </div>

      {/* График XP нормы за год (спарклайн XpHistoryChart ниже) */}
      {wv.xpHistory && xpHistory && xpHistory.points.length > 0 && (
        <section
          className={`rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 ${pad}`}
        >
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              История XP нормы за год (вердикты и амнистии)
            </h3>
            <span className="font-mono-num text-[13px] font-bold text-slate-900 dark:text-slate-100">
              {xpHistory.current} из {xpHistory.start}
            </span>
          </div>
          <div className="mt-3">
            <XpHistoryChart data={xpHistory} />
          </div>
        </section>
      )}

      <div className={`grid grid-cols-1 lg:grid-cols-2 ${gap}`}>
        {/* Телеметрия и топы за день (из отчёта дня) */}
        {wv.activityTop && (
          <section
            className={`rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 ${pad}`}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Активность и телеметрия
              </h3>
              <Terminal className="h-4 w-4 text-slate-400" />
            </div>
            <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div>
                <div className="text-[13px] text-slate-600 dark:text-slate-400">
                  Git коммиты
                </div>
                <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                  {todayMetrics?.git_commits ?? 0}
                </div>
              </div>
              <div>
                <div className="text-[13px] text-slate-600 dark:text-slate-400">
                  Bash команд
                </div>
                <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                  {todayMetrics?.bash_commands ?? 0}
                </div>
              </div>
              <div>
                <div className="text-[13px] text-slate-600 dark:text-slate-400">
                  Клавиши
                </div>
                <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                  {todayMetrics?.keys_pressed ?? todayMetrics?.keys ?? 0}
                </div>
              </div>
              <div>
                <div className="text-[13px] text-slate-600 dark:text-slate-400">
                  Клики
                </div>
                <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                  {todayMetrics?.mouse_clicks ?? todayMetrics?.clicks ?? 0}
                </div>
              </div>
            </div>

            {todayMetrics?.telemetry && (
              <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2 text-[13px] text-slate-700 dark:border-slate-800 dark:bg-slate-800/40 dark:text-slate-300">
                Источники телеметрии:{" "}
                <span className="font-mono-num font-semibold">
                  {Object.values(todayMetrics.telemetry.sources || {}).filter(Boolean).length} /{" "}
                  {Object.keys(todayMetrics.telemetry.sources || {}).length}
                </span>
                {todayMetrics.telemetry.warnings && todayMetrics.telemetry.warnings.length > 0 && (
                  <span className="ml-2 font-semibold text-amber-700 dark:text-amber-400">
                    · Предупреждений: {todayMetrics.telemetry.warnings.length}
                  </span>
                )}
              </div>
            )}

            <div className="mt-4 grid grid-cols-1 gap-4 border-t border-slate-100 pt-3.5 sm:grid-cols-2 dark:border-slate-800">
              <div>
                <div className="text-[13px] font-semibold text-slate-700 dark:text-slate-300">
                  Топ приложений
                </div>
                <ul className="mt-2 space-y-1.5 text-[13px]">
                  {topApps.length === 0 ? (
                    <li className="text-slate-500 dark:text-slate-400">
                      Появятся после сборки отчёта дня
                    </li>
                  ) : (
                    topApps.map((item, idx) => {
                      const name = Array.isArray(item) ? item[0] : item.app;
                      const sec = Array.isArray(item) ? item[1] : item.seconds;
                      return (
                        <li key={`${name}-${idx}`} className="flex justify-between gap-2">
                          <span className="truncate text-slate-800 dark:text-slate-200">
                            {name}
                          </span>
                          <span className="font-mono-num shrink-0 text-slate-600 dark:text-slate-300">
                            {formatDuration(sec, uiPrefs.timeFormat, false)}
                          </span>
                        </li>
                      );
                    })
                  )}
                </ul>
              </div>
              <div>
                <div className="text-[13px] font-semibold text-slate-700 dark:text-slate-300">
                  Топ доменов
                </div>
                <ul className="mt-2 space-y-1.5 text-[13px]">
                  {topDomains.length === 0 ? (
                    <li className="text-slate-500 dark:text-slate-400">
                      Нет данных за сегодня
                    </li>
                  ) : (
                    topDomains.map((item, idx) => {
                      const name = Array.isArray(item) ? item[0] : item.domain;
                      const sec = Array.isArray(item) ? item[1] : item.seconds;
                      const title = Array.isArray(item) ? "" : item.title || "";
                      return (
                        <li
                          key={`${name}-${idx}`}
                          title={title || undefined}
                          className="flex justify-between gap-2"
                        >
                          <span className="truncate text-slate-800 dark:text-slate-200">
                            {name}
                          </span>
                          <span className="font-mono-num shrink-0 text-slate-600 dark:text-slate-300">
                            {formatDuration(sec, uiPrefs.timeFormat, false)}
                          </span>
                        </li>
                      );
                    })
                  )}
                </ul>
              </div>
            </div>
          </section>
        )}

        {/* Лента последних событий Пульса (pulse.jsonl) */}
        {wv.recentEvents && (
          <section
            className={`rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 ${pad}`}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Лента событий Пульса ({status.day_events_count ?? logs.pulseEvents.length})
              </h3>
            </div>
            <div className="mt-3 max-h-68 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800">
              {logs.pulseEvents.slice(0, 14).map((ev, i) => {
                const formatted = formatPulseEvent(ev);
                const toneColor =
                  formatted.tone === "danger"
                    ? "text-rose-700 dark:text-rose-400"
                    : formatted.tone === "warn"
                      ? "text-amber-700 dark:text-amber-400"
                      : formatted.tone === "positive"
                        ? "text-emerald-700 dark:text-emerald-400"
                        : "text-slate-900 dark:text-slate-100";
                return (
                  <div
                    key={`${ev.type}-${ev.wall || i}`}
                    className="flex items-center justify-between gap-3 py-2.5 text-[13px]"
                  >
                    <div className="min-w-0 truncate">
                      <span className={`font-semibold ${toneColor}`}>
                        {formatted.title}
                      </span>
                      {formatted.detail && (
                        <span className="text-slate-600 dark:text-slate-300">
                          {" · "}
                          {formatted.detail}
                        </span>
                      )}
                    </div>
                    <span className="font-mono-num shrink-0 text-[13px] text-slate-500 dark:text-slate-400">
                      {formatShortClock(ev.wall)}
                    </span>
                  </div>
                );
              })}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------ XP-график

function XpHistoryChart({ data }: { data: XpHistoryPayload }) {
  // Лёгкий SVG-спарклайн без библиотек: точки вердиктов, шаг вниз —
  // списание, вверх — амнистия. Пустые дни не рисуем — только события.
  const pts = data.points;
  if (pts.length === 0) return null;
  const W = 720;
  const H = 160;
  const maxY = Math.max(data.start, ...pts.map((p) => p.xp)) * 1.05;
  const step = pts.length > 1 ? W / (pts.length - 1) : 0;
  const y = (v: number) => H - (v / maxY) * (H - 16) - 8;
  const path = pts
    .map((p, i) => `${i === 0 ? "M" : "L"} ${i * step} ${y(p.xp)}`)
    .join(" ");
  return (
    <div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="h-40 w-full"
        role="img"
        aria-label="График XP нормы за год"
      >
        <line
          x1="0"
          x2={W}
          y1={y(data.start)}
          y2={y(data.start)}
          stroke="currentColor"
          className="text-slate-300 dark:text-slate-700"
          strokeDasharray="4 4"
        />
        <path
          d={path}
          fill="none"
          stroke="currentColor"
          className="text-emerald-600 dark:text-emerald-400"
          strokeWidth="2.5"
        />
        {pts.map((p, i) => (
          <circle
            key={p.date}
            cx={i * step}
            cy={y(p.xp)}
            r="4"
            className={
              p.delta < 0
                ? "fill-rose-500"
                : p.delta > 0
                  ? "fill-emerald-500"
                  : "fill-slate-400"
            }
          >
            <title>{`${p.date}: ${p.verdict || "—"} (${p.delta >= 0 ? "+" : ""}${p.delta} XP → ${p.xp})`}</title>
          </circle>
        ))}
      </svg>
      <div className="mt-1 flex justify-between font-mono-num text-xs text-slate-500 dark:text-slate-400">
        <span>{pts[0]?.date}</span>
        <span>
          событий: {pts.length} · провалов:{" "}
          {pts.filter((p) => p.verdict === "FAIL").length} · амнистий:{" "}
          {pts.filter((p) => p.appeal === "accept").length}
        </span>
        <span>{pts[pts.length - 1]?.date}</span>
      </div>
    </div>
  );
}
