// Экран «Календарь и отпуск»: лента дней года (тип дня + вердикт +
// штраф), смена графика работы (разрешена не всегда — кулдаун в
// status.work_days_on_schedule), оформление отпуска с завтрашнего дня,
// состояние года и архива (yearCheck: real_wipe, маркер финала) и журнал
// якорей расписания. Действия: POST /api/schedule и /api/vacation.
import { useState } from "react";
import { Archive, Calendar, History, Plane, Repeat } from "lucide-react";
import type {
  CalendarPayload,
  LiveStatus,
  UiPrefs,
  YearCheckPayload,
} from "../types/hranitel.ts";
import { formatVerdictInfo, getAccentClasses } from "../utils/formatters.ts";

interface CalendarViewProps {
  calendar: CalendarPayload;
  status: LiveStatus;
  uiPrefs: UiPrefs;
  yearCheck?: YearCheckPayload;
  busy: boolean;
  onChangeSchedule: (workDays: number, restDays: number) => Promise<void>;
  onTakeVacation: (days: number) => Promise<void>;
}

// Подписи типов дней в ленте календаря.
const DAY_TYPE_LABEL: Record<string, string> = {
  work: "Рабочий",
  rest: "Выходной",
  vacation: "Отпуск",
  before_year: "До старта",
};

export function CalendarView({
  calendar,
  status,
  uiPrefs,
  yearCheck,
  busy,
  onChangeSchedule,
  onTakeVacation,
}: CalendarViewProps) {
  const accent = getAccentClasses(uiPrefs.accentColor);
  // Черновики графика (рабочих/выходных) и длины отпуска — до кнопки.
  const [workDays, setWorkDays] = useState(String(calendar.schedule[0]));
  const [restDays, setRestDays] = useState(String(calendar.schedule[1]));
  const [vacDays, setVacDays] = useState("1");

  return (
    <div className="space-y-6">
      {/* Лента дней цикла: сегодня подсвечена, вердикты цветом */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Calendar className="h-4 w-4 text-slate-500" />
            <h2 className="font-display text-lg font-bold text-slate-900 dark:text-slate-100">
              Лента цикла ({calendar.schedule[0]}+{calendar.schedule[1]})
            </h2>
          </div>
          <div className="font-mono-num text-[13px] font-medium text-slate-600 dark:text-slate-300">
            Старт года: {calendar.year_start || "—"}
          </div>
        </div>

        <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-5 lg:grid-cols-7">
          {calendar.days.map((cell) => {
            const vInfo = formatVerdictInfo(cell.verdict);
            const bg = cell.isToday
              ? "border-emerald-500 bg-emerald-50/70 dark:border-emerald-400 dark:bg-emerald-950/30"
              : cell.type === "vacation"
                ? "border-blue-300 bg-blue-50/60 dark:border-blue-800 dark:bg-blue-950/30"
                : cell.type === "rest"
                  ? "border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-slate-800/40"
                  : "border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900";
            return (
              <div key={cell.date} className={`rounded-lg border p-3 text-[13px] ${bg}`}>
                <div className="flex items-center justify-between gap-1">
                  <span className="font-mono-num font-bold text-slate-900 dark:text-slate-100">
                    {cell.date.slice(5)}
                  </span>
                  {cell.verdict && (
                    <span className={`text-xs font-bold ${vInfo.toneClass}`}>
                      {vInfo.shortLabel}
                    </span>
                  )}
                </div>
                <div className="mt-1 text-[13px] text-slate-600 dark:text-slate-300">
                  {DAY_TYPE_LABEL[cell.type] || cell.type}
                </div>
                {cell.penalty && (
                  <div className="mt-0.5 text-xs font-semibold text-rose-700 dark:text-rose-400">
                    Штрафной
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>

      {/* Смена графика (кулдаун) и оформление отпуска */}
      <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <Repeat className="h-4 w-4" />
            <span>Смена графика работы</span>
          </div>
          <p className="mt-1.5 text-[13px] text-slate-700 dark:text-slate-300">
            Текущий: {calendar.schedule[0]}+{calendar.schedule[1]}. Отработано на графике:{" "}
            <span className="font-mono-num font-bold text-slate-900 dark:text-slate-100">
              {status.work_days_on_schedule} / {status.schedule_cooldown_workdays}
            </span>{" "}
            раб. дн.
          </p>
          <div className="mt-3.5 grid grid-cols-2 gap-3">
            <label className="text-[13px] font-medium text-slate-800 dark:text-slate-200">
              Рабочих (1–14)
              <input
                type="number"
                min={1}
                max={14}
                value={workDays}
                onChange={(e) => setWorkDays(e.target.value)}
                className="font-mono-num mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </label>
            <label className="text-[13px] font-medium text-slate-800 dark:text-slate-200">
              Выходных (0–14)
              <input
                type="number"
                min={0}
                max={14}
                value={restDays}
                onChange={(e) => setRestDays(e.target.value)}
                className="font-mono-num mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </label>
          </div>
          <button
            type="button"
            disabled={busy || !status.schedule_change_allowed}
            onClick={() => onChangeSchedule(Number(workDays), Number(restDays))}
            className={`mt-4 rounded-lg px-4 py-2 text-[13px] font-semibold disabled:opacity-40 ${accent.button}`}
          >
            Применить новый график
          </button>
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <Plane className="h-4 w-4" />
            <span>Отпуск ({calendar.vacation_balance} дн. доступно)</span>
          </div>
          <p className="mt-1.5 text-[13px] text-slate-700 dark:text-slate-300">
            Взято всего: {calendar.vacation_days_taken} дн.
            {calendar.vacation_until
              ? ` · Активен ${calendar.vacation_from ? `с ${calendar.vacation_from} ` : ""}по ${calendar.vacation_until}`
              : " · Начинается с завтрашнего дня, состояния замораживаются."}
          </p>
          <div className="mt-3.5 flex items-end gap-3">
            <label className="flex-1 text-[13px] font-medium text-slate-800 dark:text-slate-200">
              Дней отпуска
              <input
                type="number"
                min={1}
                max={Math.max(1, calendar.vacation_balance)}
                value={vacDays}
                onChange={(e) => setVacDays(e.target.value)}
                className="font-mono-num mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </label>
            <button
              type="button"
              disabled={busy || calendar.vacation_balance <= 0}
              onClick={() => onTakeVacation(Number(vacDays))}
              className={`rounded-lg px-4 py-2 text-[13px] font-semibold disabled:opacity-40 ${accent.button}`}
            >
              Оформить отпуск
            </button>
          </div>
        </section>
      </div>

      {/* Год и архив: политика финала, готовность каталога архива */}
      {yearCheck && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              <Archive className="h-4 w-4" />
              <span>Состояние года и готовность архива (year-check)</span>
            </div>
            <span className="font-mono-num text-[13px] font-semibold text-slate-700 dark:text-slate-300">
              {yearCheck.year_day !== null
                ? `День ${yearCheck.year_day} из ${yearCheck.year_total} · осталось ${yearCheck.days_left} дн.`
                : "Год не начат"}
            </span>
          </div>
          <div className="mt-3 grid grid-cols-1 gap-3 text-[13px] md:grid-cols-2">
            <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
              <div className="text-slate-600 dark:text-slate-400">Назначение архива</div>
              <div className="mt-0.5 font-mono-num font-semibold text-slate-900 dark:text-slate-100">
                {yearCheck.archive_dir || "не задано"}
              </div>
              <div
                className={`mt-1 font-medium ${
                  yearCheck.archive_ok
                    ? "text-emerald-700 dark:text-emerald-400"
                    : "text-rose-700 dark:text-rose-400"
                }`}
              >
                {yearCheck.archive_ok ? "Готов к записи: " : "Требует внимания: "}
                {yearCheck.archive_note}
              </div>
            </div>
            <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
              <div className="text-slate-600 dark:text-slate-400">Политика финала года</div>
              <div className="mt-0.5 font-semibold text-slate-900 dark:text-slate-100">
                {yearCheck.real_wipe
                  ? "Боевой режим (после подтверждённого архива)"
                  : "Испытательный обратимый режим (HRANITEL_REAL_WIPE=0)"}
              </div>
              {yearCheck.wipe_marker && (
                <div className="mt-1 text-rose-700 dark:text-rose-400">
                  Маркер финала: {yearCheck.wipe_marker.mode} — {yearCheck.wipe_marker.reason}
                </div>
              )}
            </div>
          </div>
        </section>
      )}

      {/* История смен расписания (якоря отсчёта циклов) */}
      {calendar.anchor_log && calendar.anchor_log.length > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <History className="h-4 w-4" />
            <span>Журнал якорей расписания ({calendar.anchor_log.length})</span>
          </div>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full border-collapse text-left text-[13px]">
              <thead className="border-b border-slate-200 text-slate-600 dark:border-slate-800 dark:text-slate-400">
                <tr>
                  <th className="py-2 pr-4 font-semibold">Действует с</th>
                  <th className="py-2 pr-4 font-semibold">Якорь отсчёта</th>
                  <th className="py-2 font-semibold">График</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {calendar.anchor_log.map((row, idx) => (
                  <tr key={`${row.from}-${idx}`}>
                    <td className="font-mono-num py-2 pr-4 text-slate-900 dark:text-slate-100">
                      {row.from}
                    </td>
                    <td className="font-mono-num py-2 pr-4 text-slate-700 dark:text-slate-300">
                      {row.anchor}
                    </td>
                    <td className="font-mono-num py-2 font-semibold text-slate-900 dark:text-slate-100">
                      {row.schedule.work_days}+{row.schedule.rest_days}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
