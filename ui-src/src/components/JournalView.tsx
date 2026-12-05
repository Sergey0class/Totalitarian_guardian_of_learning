// Экран «Журнал и апелляции»: список дней с вердиктами (выбор кликом),
// карточка дня — метрики, телеметрия, целостность времени, посещённые
// страницы, текст разбора; апелляция на проваленный день и история
// апелляций; поиск по базе страниц (pages.db через /api/pages) и метки
// полезности сайтов (/api/site-marks). Часть данных экран тянет сам.
import { useEffect, useState } from "react";
import {
  Database,
  FileBarChart2,
  Gavel,
  Globe,
  Play,
  Search,
  Send,
  ShieldCheck,
  Tag,
} from "lucide-react";
import { api } from "../api/client.ts";
import type {
  JournalPayload,
  LiveStatus,
  PageHistoryItem,
  SiteMarksPayload,
  UiPrefs,
} from "../types/hranitel.ts";
import {
  formatAppealStatusInfo,
  formatDuration,
  formatShortClock,
  formatVerdictInfo,
  getAccentClasses,
} from "../utils/formatters.ts";

interface JournalViewProps {
  journal: JournalPayload;
  status: LiveStatus;
  uiPrefs: UiPrefs;
  busy: boolean;
  onRunEvening: (date?: string, analysis?: boolean) => void;
  onSubmitAppeal: (date: string, text: string) => Promise<boolean>;
  onRunSummary: (period: string) => Promise<void>;
}

export function JournalView({
  journal,
  status,
  uiPrefs,
  busy,
  onRunEvening,
  onSubmitAppeal,
  onRunSummary,
}: JournalViewProps) {
  const accent = getAccentClasses(uiPrefs.accentColor);
  // Выбранный день (по умолчанию — последний в журнале), черновик текста
  // апелляции и флаг «с ИИ-разбором» для вечернего отчёта.
  const [selectedDate, setSelectedDate] = useState<string>(
    journal.days[0]?.date || status.date,
  );
  const [appealText, setAppealText] = useState("");
  const [withAnalysis, setWithAnalysis] = useState(false);

  // Страницы из pages.db: строка поиска, результаты, наличие базы, загрузка.
  const [pagesQuery, setPagesQuery] = useState("");
  const [pagesItems, setPagesItems] = useState<PageHistoryItem[]>([]);
  const [pagesTotal, setPagesTotal] = useState(0);
  const [pagesDbExists, setPagesDbExists] = useState(true);
  const [loadingPages, setLoadingPages] = useState(false);

  // Запрос /api/pages (50 записей) с поисковой строкой.
  const loadPages = async (q: string) => {
    setLoadingPages(true);
    try {
      const res = await api.getPages(q, 50);
      setPagesItems(res.items || []);
      setPagesTotal(res.total || 0);
      setPagesDbExists(res.dbExists);
    } catch {
      // ignore transient error
    } finally {
      setLoadingPages(false);
    }
  };

  // Первая загрузка страниц при появлении журнала.
  useEffect(() => {
    loadPages("");
  }, [journal.days.length]);

  // Выбранный день, его апелляционная карточка и детали штрафа.
  const activeDay =
    journal.days.find((d) => d.date === selectedDate) || journal.days[0];
  const appealable = journal.appealableDays.find(
    (a) => a.date === activeDay?.date,
  );
  const dayPunish = activeDay ? journal.punishDetail?.[activeDay.date] : undefined;

  // Отправка апелляции; поле очищаем только после успеха сервера.
  const handleAppeal = async () => {
    if (!activeDay || !appealText.trim()) return;
    // v1.8.0-ревью: при отказе сервера (квота, сеть) набранный текст
    // исчезал — очищаем поле только после успешной отправки.
    const ok = await onSubmitAppeal(activeDay.date, appealText.trim());
    if (ok) setAppealText("");
  };

  const activeVerdict = formatVerdictInfo(activeDay?.verdict?.verdict);
  const m = activeDay?.metrics;
  const ti = m?.time_integrity;
  const tel = m?.telemetry;
  const topApps = m?.top_apps || [];
  const topDomains = m?.top_domains || [];
  const unusefulHostEntries = Object.entries(m?.unuseful_hosts || {});

  // v1.8.0: метки сайтов (журнал → «Страницы и метки»): просмотр
  // и правка ответов контекстной капчи + белый список из правил года
  const [marks, setMarks] = useState<SiteMarksPayload | null>(null);
  const loadMarks = async () => {
    try {
      setMarks(await api.getSiteMarks());
    } catch {
      setMarks(null);
    }
  };
  useEffect(() => {
    loadMarks();
  }, [journal.days.length]);
  // Смена метки сайта (POST /api/site-marks/set) + обновление списка.
  const setMark = async (host: string, section: string, useful: boolean) => {
    try {
      await api.setSiteMark(host, section, useful);
      await loadMarks();
    } catch {
      /* ошибка уже показана глобально? молча обновим список */
      await loadMarks();
    }
  };

  return (
    <div className="space-y-6">
      {/* Слева — список дней, справа — карточка выбранного дня */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="space-y-2.5 border-b border-slate-100 pb-3.5 dark:border-slate-800">
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
                Дни журнала ({journal.days.length})
              </h2>
              <button
                type="button"
                disabled={busy}
                onClick={() => onRunEvening(status.date, withAnalysis)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-semibold ${accent.button}`}
              >
                <Play className="h-3.5 w-3.5" />
                Вечерний отчёт
              </button>
            </div>
            <label className="flex cursor-pointer items-start gap-2 text-[13px] text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                checked={withAnalysis}
                onChange={(e) => setWithAnalysis(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded accent-emerald-600"
              />
              <span>
                С разбором наставника от ИИ
                <span className="block text-[11px] text-slate-500 dark:text-slate-400">
                  Разовая опция для кнопки «Вечерний отчёт»: сверх обычного
                  вердикта дописывается текстовый разбор дня. Не связано с
                  приватностью (Настройки → «Отправлять тексты страниц»).
                </span>
              </span>
            </label>
          </div>
          <div className="mt-2 max-h-[620px] divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800">
            {journal.days.map((d) => {
              const vInfo = formatVerdictInfo(d.verdict?.verdict);
              const isSelected = activeDay?.date === d.date;
              return (
                <button
                  key={d.date}
                  type="button"
                  onClick={() => setSelectedDate(d.date)}
                  className={`flex w-full items-center justify-between rounded-md px-3 py-3 text-left transition-colors ${
                    isSelected
                      ? accent.activeNav
                      : "hover:bg-slate-50 dark:hover:bg-slate-800/50"
                  }`}
                >
                  <div>
                    <div className="font-mono-num text-sm font-semibold text-slate-900 dark:text-slate-100">
                      {d.date}
                    </div>
                    <div className="font-mono-num text-[13px] text-slate-600 dark:text-slate-300">
                      Работа: {formatDuration(d.metrics?.work_s, uiPrefs.timeFormat, false)}
                    </div>
                  </div>
                  <span className={`text-[13px] font-bold ${vInfo.toneClass}`}>
                    {vInfo.shortLabel}
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        <section className="space-y-5 rounded-xl border border-slate-200 bg-white p-5 lg:col-span-2 dark:border-slate-800 dark:bg-slate-900">
          {!activeDay ? (
            <div className="py-12 text-center text-sm text-slate-500">
              Нет сохранённых отчётов.
            </div>
          ) : (
            <>
              <div className="flex flex-col gap-3 border-b border-slate-100 pb-4 sm:flex-row sm:items-start sm:justify-between dark:border-slate-800">
                <div className="min-w-0 flex-1">
                  <div className="font-mono-num text-xl font-bold text-slate-900 dark:text-slate-100">
                    {activeDay.date}
                  </div>
                  <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">
                    {activeDay.verdict?.reason || "Вердикт ещё не вынесен."}
                  </p>
                  {m?.generated_at && (
                    <div className="mt-1 font-mono-num text-[13px] text-slate-500 dark:text-slate-400">
                      Отчёт собран в {m.generated_at.slice(11, 16)} — активность позже не учтена
                    </div>
                  )}
                  {(activeDay.verdict?.api?.model || activeDay.verdict?.source) && (
                    <div className="mt-1 font-mono-num text-[13px] text-slate-500 dark:text-slate-400">
                      Судья:{" "}
                      {activeDay.verdict.api?.model
                        ? `${activeDay.verdict.api.model} (${activeDay.verdict.api.status})`
                        : activeDay.verdict.source}
                    </div>
                  )}
                </div>
                <div className="shrink-0 sm:text-right">
                  <span className={`text-base font-extrabold ${activeVerdict.toneClass}`}>
                    {activeVerdict.label}
                  </span>
                  {dayPunish && (
                    <div className="mt-1 font-mono-num text-[13px] font-semibold text-rose-700 dark:text-rose-400">
                      Штраф: {dayPunish.xp_delta} XP ({dayPunish.ladder_pct}% по лестнице)
                    </div>
                  )}
                </div>
              </div>

              {appealable && (
                <div className="rounded-lg border border-amber-300 bg-amber-50 p-4 dark:border-amber-700/60 dark:bg-amber-950/30">
                  <div className="flex items-center gap-2 text-sm font-bold text-amber-900 dark:text-amber-200">
                    <Gavel className="h-4 w-4" />
                    Апелляция на проваленный день ({status.appeals_quota - status.appeals_used} из {status.appeals_quota} квоты)
                  </div>
                  {appealable.existing ? (
                    <p className="mt-1.5 text-[13px] text-slate-800 dark:text-slate-200">
                      Подана:{" "}
                      <strong>{formatAppealStatusInfo(appealable.existing.status).label}</strong> —{" "}
                      {appealable.existing.reason || appealable.existing.last_note}
                    </p>
                  ) : appealable.canAppeal ? (
                    <div className="mt-2.5 space-y-2.5">
                      <textarea
                        rows={2}
                        value={appealText}
                        onChange={(e) => setAppealText(e.target.value)}
                        placeholder="Опишите уважительную причину сбоя или форс-мажора..."
                        className="w-full rounded-lg border border-amber-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-amber-700 dark:bg-slate-900 dark:text-slate-100"
                      />
                      <button
                        type="button"
                        disabled={busy || !appealText.trim()}
                        onClick={handleAppeal}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-4 py-2 text-[13px] font-semibold text-white hover:bg-amber-700 disabled:opacity-40"
                      >
                        <Send className="h-4 w-4" />
                        Подать апелляцию
                      </button>
                    </div>
                  ) : (
                    <p className="mt-1 text-[13px] text-slate-700 dark:text-slate-300">
                      Недоступна: {appealable.note}
                    </p>
                  )}
                </div>
              )}

              <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <div>
                  <div className="text-[13px] text-slate-600 dark:text-slate-400">
                    Чистая работа
                  </div>
                  <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                    {formatDuration(
                      m?.clean_work_s ?? m?.work_s,
                      uiPrefs.timeFormat,
                      false,
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-[13px] text-slate-600 dark:text-slate-400">
                    Перерывы
                  </div>
                  <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                    {formatDuration(m?.break_s, uiPrefs.timeFormat, false)}
                    {typeof m?.breaks_count === "number" ? ` (${m.breaks_count}×)` : ""}
                  </div>
                </div>
                <div>
                  <div className="text-[13px] text-slate-600 dark:text-slate-400">
                    Потери
                  </div>
                  <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                    {formatDuration(m?.loss_s, uiPrefs.timeFormat, false)}
                  </div>
                  {m?.loss_reasons && (
                    <div className="font-mono-num text-xs text-slate-500 dark:text-slate-400">
                      тишина {formatDuration(m.loss_reasons.afk, uiPrefs.timeFormat, false)} · проверки{" "}
                      {formatDuration(m.loss_reasons.captcha, uiPrefs.timeFormat, false)}
                    </div>
                  )}
                </div>
                <div>
                  <div className="text-[13px] text-slate-600 dark:text-slate-400">
                    Неполезно / неподтв.
                  </div>
                  <div className="font-mono-num text-base font-bold text-slate-900 dark:text-slate-100">
                    {formatDuration(m?.unuseful_s ?? 0, uiPrefs.timeFormat, false)} /{" "}
                    {formatDuration(m?.unverified_s, uiPrefs.timeFormat, false)}
                  </div>
                  {unusefulHostEntries.length > 0 && (
                    <div className="font-mono-num text-xs text-slate-500 dark:text-slate-400">
                      {unusefulHostEntries.map(([h]) => h).join(", ")}
                    </div>
                  )}
                </div>
                <div>
                  <div className="text-[13px] text-slate-600 dark:text-slate-400">
                    Git / Файлы
                  </div>
                  <div className="font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                    {m?.git_commits ?? 0} / {m?.files_changed ?? 0}
                  </div>
                </div>
                <div>
                  <div className="text-[13px] text-slate-600 dark:text-slate-400">
                    Bash / Jupyter
                  </div>
                  <div className="font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                    {m?.bash_commands ?? 0} / {m?.ipython_commands ?? 0}
                  </div>
                </div>
                <div>
                  <div className="text-[13px] text-slate-600 dark:text-slate-400">
                    Клавиши / Клики
                  </div>
                  <div className="font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                    {m?.keys_pressed ?? m?.keys ?? 0} / {m?.mouse_clicks ?? m?.clicks ?? 0}
                  </div>
                </div>
                <div>
                  <div className="text-[13px] text-slate-600 dark:text-slate-400">
                    Проверки (ок / провал)
                  </div>
                  <div className="font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                    {m?.captcha?.ok ?? 0} / {m?.captcha?.fail ?? 0}
                    {m?.captcha?.forgiven_min ? ` (+${m.captcha.forgiven_min}м)` : ""}
                  </div>
                </div>
              </div>

              {(topApps.length > 0 || topDomains.length > 0) && (
                <div className="grid grid-cols-1 gap-4 border-t border-slate-100 pt-4 sm:grid-cols-2 dark:border-slate-800">
                  <div>
                    <div className="text-[13px] font-semibold text-slate-700 dark:text-slate-300">
                      Топ приложений дня
                    </div>
                    <ul className="mt-1.5 space-y-1 text-[13px]">
                      {topApps.slice(0, 5).map((item, idx) => {
                        const name = Array.isArray(item) ? item[0] : item.app;
                        const sec = Array.isArray(item) ? item[1] : item.seconds;
                        return (
                          <li key={`${name}-${idx}`} className="flex justify-between gap-2">
                            <span className="truncate text-slate-800 dark:text-slate-200">{name}</span>
                            <span className="font-mono-num shrink-0 text-slate-600 dark:text-slate-300">
                              {formatDuration(sec, uiPrefs.timeFormat, false)}
                            </span>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                  <div>
                    <div className="text-[13px] font-semibold text-slate-700 dark:text-slate-300">
                      Топ доменов дня
                    </div>
                    <ul className="mt-1.5 space-y-1 text-[13px]">
                      {topDomains.slice(0, 5).map((item, idx) => {
                        const name = Array.isArray(item) ? item[0] : item.domain;
                        const sec = Array.isArray(item) ? item[1] : item.seconds;
                        return (
                          <li key={`${name}-${idx}`} className="flex justify-between gap-2">
                            <span className="truncate text-slate-800 dark:text-slate-200">{name}</span>
                            <span className="font-mono-num shrink-0 text-slate-600 dark:text-slate-300">
                              {formatDuration(sec, uiPrefs.timeFormat, false)}
                            </span>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                </div>
              )}

              {(tel || ti) && (
                <div className="grid grid-cols-1 gap-4 border-t border-slate-100 pt-4 text-[13px] sm:grid-cols-2 dark:border-slate-800">
                  {tel && (
                    <div>
                      <div className="font-semibold text-slate-700 dark:text-slate-300">
                        Полнота телеметрии
                      </div>
                      {/* v1.14.3 (баг №5): это снимок на момент сбора отчёта —
                          иначе строка «не работает» читалась как live и
                          противоречила вкладке «Диагностика» */}
                      <div className="mt-0.5 text-[11px] italic text-slate-500 dark:text-slate-400">
                        Снимок на момент сбора отчёта{m?.generated_at ? ` (${m.generated_at.slice(11, 16)})` : ""}; текущее состояние — вкладка «Диагностика».
                      </div>
                      <ul className="mt-1.5 space-y-1">
                        {Object.entries(tel.sources || {}).map(([src, ok]) => {
                          const reason = tel.sources_detail?.[src]?.reason;
                          return (
                            <li key={src} className="flex justify-between gap-2">
                              <span className="truncate text-slate-600 dark:text-slate-300">{src}</span>
                              <span
                                className={ok
                                  ? "shrink-0 font-semibold text-emerald-700 dark:text-emerald-400"
                                  : "shrink-0 max-w-[55%] text-right font-semibold text-amber-700 dark:text-amber-400"}
                                title={reason || undefined}
                              >
                                {ok ? "жив" : reason || "молчит"}
                              </span>
                            </li>
                          );
                        })}
                      </ul>
                      {typeof tel.ext_seen_age_s === "number" && (
                        <div className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                          Контакт расширения: {Math.round(tel.ext_seen_age_s / 60)} мин назад (снимок).
                        </div>
                      )}
                    </div>
                  )}
                  {ti && (
                    <div>
                      <div className="flex items-center gap-1.5 font-semibold text-slate-700 dark:text-slate-300">
                        <ShieldCheck className="h-4 w-4 text-slate-500" />
                        Целостность времени
                      </div>
                      <div className="mt-1.5 space-y-1 text-slate-600 dark:text-slate-300">
                        <div>
                          chrony: <span className="font-mono-num">{ti.chrony_system_time || "—"}</span>
                        </div>
                        <div>
                          HTTP-сверка:{" "}
                          <span className="font-mono-num">
                            {ti.http_date_diff_s === null || ti.http_date_diff_s === undefined
                              ? "не проверялась"
                              : `${ti.http_date_diff_s} с`}
                          </span>
                        </div>
                        <div>
                          auditd (смена времени):{" "}
                          <span className="font-mono-num font-semibold">
                            {ti.audit_time_change_lines === null || ti.audit_time_change_lines === undefined
                              ? "не проверялось (ausearch недоступен)"
                              : `${ti.audit_time_change_lines} записей`}
                          </span>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {activeDay.pages && activeDay.pages.length > 0 && (
                <div className="border-t border-slate-100 pt-4 dark:border-slate-800">
                  <div className="flex items-center gap-1.5 text-[13px] font-semibold text-slate-700 dark:text-slate-300">
                    <Globe className="h-4 w-4 text-slate-500" />
                    Страницы за день ({activeDay.pages.length})
                  </div>
                  <div className="mt-2 max-h-48 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
                    {activeDay.pages.map((p, idx) => (
                      <div key={idx} className="px-3 py-2 text-[13px]">
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-medium text-slate-900 dark:text-slate-100">
                            {p.title || p.url}
                          </span>
                          <span className="font-mono-num shrink-0 text-xs text-slate-500 dark:text-slate-400">
                            {p.incognito ? "[инкогнито] " : ""}
                            {p.ts ? formatShortClock(p.ts) : ""}
                          </span>
                        </div>
                        <div className="truncate font-mono-num text-xs text-slate-500 dark:text-slate-400">
                          {p.url}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {activeDay.markdown && (
                <div className="border-t border-slate-100 pt-4 dark:border-slate-800">
                  <div className="text-[13px] font-semibold text-slate-700 dark:text-slate-300">
                    Текст разбора дня
                  </div>
                  <pre className="mt-2 whitespace-pre-wrap rounded-lg bg-slate-50 p-3.5 font-sans text-[13px] leading-relaxed text-slate-800 dark:bg-slate-800/70 dark:text-slate-200">
                    {activeDay.markdown}
                  </pre>
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {/* История апелляций года */}
      {journal.appealsLog.length > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2">
            <Gavel className="h-4 w-4 text-slate-500" />
            <h3 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              История апелляций года ({journal.appealsLog.length})
            </h3>
          </div>
          <div className="mt-3 divide-y divide-slate-100 dark:divide-slate-800">
            {journal.appealsLog.map((a, idx) => {
              const stInfo = formatAppealStatusInfo(a.status);
              return (
                <div key={`${a.date}-${idx}`} className="py-3 text-[13px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono-num font-bold text-slate-900 dark:text-slate-100">
                      {a.date}
                    </span>
                    <span className={`font-semibold ${stInfo.toneClass}`}>{stInfo.label}</span>
                  </div>
                  <div className="mt-1 text-slate-700 dark:text-slate-300">
                    Причина ученика: {a.text}
                  </div>
                  {(a.reason || a.last_note) && (
                    <div className="mt-0.5 text-slate-600 dark:text-slate-400">
                      Решение: {a.reason || a.last_note}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Поиск по базе посещённых страниц (pages.db) */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Database className="h-4 w-4 text-slate-500" />
            <h3 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              База посещённых страниц (pages.db · {pagesTotal})
            </h3>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              loadPages(pagesQuery);
            }}
            className="flex items-center gap-2"
          >
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
              <input
                type="text"
                value={pagesQuery}
                onChange={(e) => setPagesQuery(e.target.value)}
                placeholder="Поиск по URL, заголовку или тексту..."
                className="w-64 rounded-lg border border-slate-300 bg-white py-1.5 pl-8 pr-3 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </div>
            <button
              type="submit"
              disabled={loadingPages}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-[13px] font-medium text-slate-800 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              Найти
            </button>
          </form>
        </div>

        <div className="mt-3 max-h-72 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800">
          {!pagesDbExists ? (
            <div className="py-6 text-center text-sm text-slate-500">
              База pages.db ещё не создана (расширение браузера не отправляло страницы).
            </div>
          ) : pagesItems.length === 0 ? (
            <div className="py-6 text-center text-sm text-slate-500">
              Записей по запросу не найдено.
            </div>
          ) : (
            pagesItems.map((pg) => (
              <div key={pg.id} className="py-3 text-[13px]">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-slate-900 dark:text-slate-100">
                    {pg.title || pg.domain || pg.url}
                  </span>
                  <span className="font-mono-num text-xs text-slate-500 dark:text-slate-400">
                    {pg.incognito ? "инкогнито · " : ""}
                    {pg.domain} · {formatShortClock(pg.ts)}
                  </span>
                </div>
                <div className="truncate font-mono-num text-xs text-slate-500 dark:text-slate-400">
                  {pg.url}
                </div>
                {pg.snippet && (
                  <p className="mt-1 line-clamp-2 text-slate-600 dark:text-slate-300">
                    {pg.snippet}
                  </p>
                )}
              </div>
            ))
          )}
        </div>
      </section>

      {/* v1.8.0: метки полезности сайтов — ответы контекстной капчи.
          Просмотр и правка здесь; капча в браузере спрашивает только
          неразмеченное. Белый список — правило года useful_domains. */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Tag className="h-4 w-4 text-slate-500" />
            <h3 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              Метки сайтов ({marks?.marks.length ?? 0})
            </h3>
          </div>
          <button
            type="button"
            onClick={loadMarks}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-[13px] font-medium text-slate-800 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            Обновить
          </button>
        </div>

        {marks?.whitelist && marks.whitelist.length > 0 && (
          <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-[13px] text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200">
            Белый список (useful_domains, капча не спрашивает):{" "}
            <span className="font-mono-num font-semibold">
              {marks.whitelist.join(", ")}
            </span>
          </div>
        )}

        {marks?.error && (
          <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[13px] text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
            {marks.error}
          </div>
        )}

        <div className="mt-3 max-h-80 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800">
          {!marks || marks.marks.length === 0 ? (
            <div className="py-6 text-center text-sm text-slate-500 dark:text-slate-400">
              Меток пока нет: капча «Это полезный сайт?» появится в браузере
              при первом заходе на новый сайт или раздел.
            </div>
          ) : (
            marks.marks.map((mk) => (
              <div
                key={`${mk.host}/${mk.section}`}
                className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-[13px]"
              >
                <div className="min-w-0">
                  <span className="font-mono-num font-semibold text-slate-900 dark:text-slate-100">
                    {mk.host}
                    {mk.section ? (
                      <span className="text-slate-500 dark:text-slate-400">
                        /{mk.section}
                      </span>
                    ) : (
                      <span className="ml-1.5 text-[11px] font-medium text-slate-500 dark:text-slate-400">
                        (весь сайт)
                      </span>
                    )}
                  </span>
                  <span className="ml-2 text-xs text-slate-500 dark:text-slate-400">
                    {mk.source === "whitelist"
                      ? "белый список"
                      : mk.source === "ui"
                        ? "изменено в UI"
                        : "капча"}
                    {" · последний заход "}
                    {mk.last_ts ? formatShortClock(mk.last_ts) : "—"}
                  </span>
                </div>
                <div className="flex shrink-0 gap-1.5">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setMark(mk.host, mk.section, true)}
                    className={`rounded-md px-2.5 py-1 text-xs font-semibold ${
                      mk.useful
                        ? "bg-emerald-600 text-white"
                        : "border border-slate-300 text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800"
                    }`}
                  >
                    Полезный
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setMark(mk.host, mk.section, false)}
                    className={`rounded-md px-2.5 py-1 text-xs font-semibold ${
                      !mk.useful
                        ? "bg-rose-600 text-white"
                        : "border border-slate-300 text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800"
                    }`}
                  >
                    Не полезный
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </section>

      {/* Сводки периодов: сборка кнопками, результат — текстом */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <FileBarChart2 className="h-4 w-4 text-slate-500" />
            <h3 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              Сводки периодов ({journal.summaries.length})
            </h3>
          </div>
          <div className="flex flex-wrap gap-2">
            {[
              { id: "month", label: "Месяц" },
              { id: "quarter", label: "Квартал" },
              { id: "half", label: "Полгода" },
              { id: "year", label: "Год" },
            ].map((p) => (
              <button
                key={p.id}
                type="button"
                disabled={busy}
                onClick={() => onRunSummary(p.id)}
                className="rounded-lg border border-slate-300 px-3.5 py-1.5 text-[13px] font-medium text-slate-800 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
              >
                Собрать: {p.label}
              </button>
            ))}
          </div>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
          {journal.summaries.map((s) => (
            <div
              key={s.file}
              className="rounded-lg border border-slate-200 p-4 dark:border-slate-800"
            >
              <div className="font-mono-num text-sm font-bold text-slate-900 dark:text-slate-100">
                {s.file}
              </div>
              <pre className="mt-2 max-h-52 overflow-y-auto whitespace-pre-wrap font-sans text-[13px] leading-relaxed text-slate-700 dark:text-slate-300">
                {s.content}
              </pre>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
