// Экран «Диагностика и логи»: самопроверка системы (hranitel doctor),
// инциденты каскада ИИ-судьи (API_инциденты.log), журналы компонентов с
// фильтром по уровню/строке и порядком, и полные логи systemd-служб —
// journalctl через /api/service-logs (200 строк, при смене службы).
// v1.14.4 (баг-репорт №12): кнопка «Скачать логи» — сервер собирает
// архив zip (включая привилегированные файлы), ключи API замазаны.
import { useEffect, useState } from "react";
import {
  AlertOctagon,
  ArrowUpDown,
  CheckCircle2,
  Download,
  ScrollText,
  ServerCog,
  Stethoscope,
  XCircle,
} from "lucide-react";
import type { DoctorPayload, LogsPayload, ServiceLogsPayload } from "../types/hranitel.ts";
import { api } from "../api/client.ts";
import { filterLogLines } from "../utils/formatters.ts";

interface DiagnosticsViewProps {
  doctor: DoctorPayload;
  logs: LogsPayload;
}

export function DiagnosticsView({ doctor, logs }: DiagnosticsViewProps) {
  const components = Object.keys(logs.componentLogs);
  // Журналы компонентов: выбранный файл, фильтр уровня, поиск, порядок.
  const [selectedComp, setSelectedComp] = useState<string>(
    components[0] || "pulse",
  );
  const [levelFilter, setLevelFilter] = useState<string>("ALL");
  const [query, setQuery] = useState("");
  const [newestFirst, setNewestFirst] = useState(true);

  // Строки выбранного журнала: разворот порядка + фильтрация.
  const activeLines = logs.componentLogs[selectedComp] || [];
  const orderedLines = newestFirst ? activeLines : [...activeLines].reverse();
  const filteredLines = filterLogLines(orderedLines, query, levelFilter);
  const incidents = logs.apiIncidents || [];

  // v1.8.0: ПОЛНЫЕ логи служб (journalctl, последние 200 строк) —
  // раньше были только файлы компонент
  const SERVICE_UNITS: { id: string; label: string }[] = [
    { id: "pulse", label: "Пульс (демон)" },
    { id: "ui", label: "Web UI" },
    { id: "evening", label: "Вечерний судья" },
    { id: "year", label: "Проверка года" },
    { id: "agent", label: "Агент сеанса" },
    { id: "pages", label: "Приёмник страниц" },
    { id: "aw", label: "ActivityWatch" },
  ];
  // Текущая systemd-служба и её журнал (отдельный ленивый запрос).
  const [serviceUnit, setServiceUnit] = useState("pulse");
  const [serviceLogs, setServiceLogs] = useState<ServiceLogsPayload | null>(null);
  const [serviceLoading, setServiceLoading] = useState(false);
  // Хвост journalctl службы (200 строк); отказ — строкой-ошибкой.
  const loadServiceLogs = async (unit: string) => {
    setServiceLoading(true);
    try {
      setServiceLogs(await api.getServiceLogs(unit, 200));
    } catch {
      setServiceLogs({ ok: false, unit, lines: [], error: "служба не отвечает" });
    } finally {
      setServiceLoading(false);
    }
  };
  // Ленивая загрузка при смене выбранной службы.
  useEffect(() => {
    loadServiceLogs(serviceUnit);
  }, [serviceUnit]);

  // v1.14.4 (баг-репорт №12): выгрузка архива логов одной кнопкой —
  // не нужно собирать файлы по привилегированным папкам руками.
  const [exporting, setExporting] = useState(false);
  const [exportNote, setExportNote] = useState("");
  const exportLogs = async () => {
    setExporting(true);
    setExportNote("");
    try {
      const name = await api.exportLogs();
      setExportNote(`Архив скачан: ${name}`);
    } catch (e) {
      setExportNote(e instanceof Error ? e.message : "Не удалось собрать архив");
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Самопроверка системы: чек-лист doctor с подсказками */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Stethoscope className="h-4 w-4 text-slate-500" />
            <h2 className="font-display text-lg font-bold text-slate-900 dark:text-slate-100">
              Самопроверка системы (hranitel doctor)
            </h2>
          </div>
          <span className="font-mono-num text-[13px] font-semibold text-slate-700 dark:text-slate-300">
            {doctor.passed} / {doctor.total} пройдено · {doctor.isWsl ? "WSL 2" : "Linux"}
          </span>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
          {doctor.checks.map((c) => (
            <div
              key={c.name}
              className="flex items-start gap-3 rounded-lg border border-slate-200 p-3.5 dark:border-slate-800"
            >
              {c.ok ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />
              ) : (
                <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-500" />
              )}
              <div className="min-w-0">
                <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                  {c.name}
                </div>
                <div className="mt-0.5 text-[13px] text-slate-600 dark:text-slate-300">
                  {c.detail}
                </div>
                {c.hint && (
                  <div className="mt-1 text-[13px] font-medium text-amber-700 dark:text-amber-400">
                    Подсказка: {c.hint}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Инциденты отказа всего каскада API */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <AlertOctagon className="h-4 w-4 text-amber-500" />
            <h3 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              Инциденты каскада ИИ-судьи (API_инциденты.log)
            </h3>
          </div>
          <span className="font-mono-num text-[13px] text-slate-600 dark:text-slate-300">
            Записей: {incidents.length}
          </span>
        </div>
        {incidents.length === 0 ? (
          <p className="mt-2.5 text-[13px] text-slate-600 dark:text-slate-300">
            Инцидентов отказа всего каскада API не зафиксировано.
          </p>
        ) : (
          <div className="mt-3 max-h-48 overflow-y-auto rounded-lg bg-slate-950 p-3.5 font-mono-num text-[13px] leading-relaxed text-amber-200">
            {incidents.map((ln, i) => (
              <div key={i}>{ln}</div>
            ))}
          </div>
        )}
      </section>

      {/* Журналы компонентов (файлы .log) с фильтрами */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ScrollText className="h-4 w-4 text-slate-500" />
            <h3 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              Журналы компонентов
            </h3>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Фильтр строк..."
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
            <select
              value={levelFilter}
              onChange={(e) => setLevelFilter(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            >
              <option value="ALL">Все уровни</option>
              <option value="DBG">DBG</option>
              <option value="INFO">INFO</option>
              <option value="WARN">WARN</option>
              <option value="ERR">ERR</option>
            </select>
            <button
              type="button"
              onClick={() => setNewestFirst(!newestFirst)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-[13px] font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <ArrowUpDown className="h-3.5 w-3.5" />
              {newestFirst ? "Сначала новые" : "Сначала старые"}
            </button>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap gap-1.5 border-b border-slate-100 pb-3 dark:border-slate-800">
          {components.length === 0 ? (
            <span className="text-[13px] text-slate-500">Логи компонентов пока пусты</span>
          ) : (
            components.map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => setSelectedComp(c)}
                className={`rounded-md px-3 py-1.5 font-mono-num text-[13px] font-medium ${
                  selectedComp === c
                    ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                    : "bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-200"
                }`}
              >
                {c}.log ({logs.componentLogs[c]?.length || 0})
              </button>
            ))
          )}
        </div>

        <div className="mt-3 max-h-88 overflow-y-auto rounded-lg bg-slate-950 p-4 font-mono-num text-[13px] leading-relaxed text-slate-100">
          {filteredLines.length === 0 ? (
            <div className="text-slate-400">Нет записей, подходящих под фильтр.</div>
          ) : (
            filteredLines.map((ln, idx) => <div key={idx}>{ln}</div>)
          )}
        </div>
      </section>

      {/* Полные логи systemd-служб (journalctl) */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ServerCog className="h-4 w-4 text-slate-500" />
            <h3 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              Логи служб systemd (journalctl, последние 200 строк)
            </h3>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {/* v1.14.4: кнопка «Скачать логи» — архив собирает сервер —
                включая root-файлы (телеметрия, журналы, вердикты),
                ключи API в копии конфига замазаны */}
            <button
              type="button"
              disabled={exporting}
              onClick={() => exportLogs()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-[13px] font-semibold text-slate-800 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <Download className="h-3.5 w-3.5" />
              {exporting ? "Собираю архив…" : "Скачать логи (архив)"}
            </button>
            <button
              type="button"
              disabled={serviceLoading}
              onClick={() => loadServiceLogs(serviceUnit)}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-[13px] font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              {serviceLoading ? "Загрузка…" : "Обновить"}
            </button>
          </div>
        </div>
        {exportNote && (
          <p className="mt-2 text-[13px] font-medium text-emerald-700 dark:text-emerald-400">
            {exportNote}
          </p>
        )}

        <div className="mt-3 flex flex-wrap gap-1.5 border-b border-slate-100 pb-3 dark:border-slate-800">
          {SERVICE_UNITS.map((u) => (
            <button
              key={u.id}
              type="button"
              onClick={() => setServiceUnit(u.id)}
              className={`rounded-md px-3 py-1.5 text-[13px] font-medium ${
                serviceUnit === u.id
                  ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-200"
              }`}
            >
              {u.label}
            </button>
          ))}
        </div>

        <div className="mt-3 max-h-88 overflow-y-auto rounded-lg bg-slate-950 p-4 font-mono-num text-[13px] leading-relaxed text-slate-100">
          {!serviceLogs || serviceLogs.lines.length === 0 ? (
            <div className="text-slate-400">
              {serviceLogs?.note ||
                serviceLogs?.error ||
                "Нет записей — служба молчит (или journalctl недоступен)."}
            </div>
          ) : (
            [...serviceLogs.lines].reverse().map((ln, idx) => (
              <div key={idx}>{ln}</div>
            ))
          )}
        </div>
      </section>
    </div>
  );
}
