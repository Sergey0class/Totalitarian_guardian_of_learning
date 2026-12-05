// Экран «Настройки и правила»: правка правил года (POST /api/rules/set —
// черновик собирается локально и уходит пачкой), общие настройки и
// приватность (POST /api/conf/set) и каскад ИИ-судьи: прогон всех точек
// (/api/api-cascade/test), добавление/удаление точек, сброс автомата
// защиты. Ввод не теряется при отказах — формы чистятся только после
// успеха (handleAddApi и runActionOk в App).
import { memo, useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Globe,
  Lock,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  Trash2,
  XCircle,
} from "lucide-react";
import type {
  ConfPayload,
  GeneralConf,
  RuleCategory,
  RuleItem,
  RulesPayload,
  UiPrefs,
} from "../types/hranitel.ts";
import {
  formatDuration,
  getAccentClasses,
  groupRulesByCategory,
  RULE_CATEGORY_LABELS,
} from "../utils/formatters.ts";

interface RulesSettingsViewProps {
  rules: RulesPayload;
  conf: ConfPayload;
  uiPrefs: UiPrefs;
  busy: boolean;
  onSaveRules: (updates: Record<string, string | number | boolean>) => Promise<void>;
  onSaveConf: (updates: GeneralConf) => Promise<void>;
  onTestCascade: () => Promise<
    { n: number; base: string; model: string; ok: boolean; latency_s: number; note: string }[]
  >;
  onAddApiEndpoint: (payload: {
    base: string;
    key: string;
    models: string;
    retries?: string;
    wait?: string;
    timeout?: string;
  }) => Promise<boolean>;
  onRemoveApiEndpoint: (n: number) => Promise<void>;
  onResetApiBreaker: () => Promise<void>;
}

// v1.14.6 (баг-лист №4): строка правила вынесена в memo-компонент.
// Раньше каждое нажатие клавиши в любом поле правил обновляло общий
// черновик и перерисовывало ВСЕ строки (десятки input'ов) — на слабом
// железе ввод подвисал на секунду. Теперь перерисовывается только
// изменённая строка: value меняется у неё одной, onChange стабилен.
const RuleRow = memo(function RuleRow({
  item,
  value,
  onChange,
}: {
  item: RuleItem;
  value: string;
  onChange: (key: string, value: string) => void;
}) {
  const val = value;
  const isDirty = val !== String(item.value);
  return (
    <div className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <div className="text-sm font-medium text-slate-900 dark:text-slate-100">
          {item.label}
        </div>
        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[13px]">
          <code className="font-mono-num text-slate-600 dark:text-slate-300">
            {item.key}
          </code>
          {item.min !== null && item.max !== null && (
            <span className="font-mono-num text-slate-500 dark:text-slate-400">
              [{item.min}…{item.max}]
            </span>
          )}
          {isDirty && (
            <span className="font-semibold text-amber-700 dark:text-amber-400">
              изменено
            </span>
          )}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        {item.type === "toggle" ? (
          <button
            type="button"
            onClick={() => onChange(item.key, val === "on" ? "off" : "on")}
            className={`rounded-lg border px-3.5 py-1.5 text-[13px] font-semibold ${
              val === "on"
                ? "border-emerald-500 bg-emerald-50 text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300"
                : "border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
            }`}
          >
            {val === "on" ? "Вкл (on)" : "Выкл (off)"}
          </button>
        ) : item.type === "select" && item.options ? (
          <select
            value={val}
            onChange={(e) => onChange(item.key, e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          >
            {item.options.map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </select>
        ) : (
          <input
            type={item.type === "int" || item.type === "float" ? "number" : "text"}
            step={item.type === "float" ? "0.1" : "1"}
            value={val}
            onChange={(e) => onChange(item.key, e.target.value)}
            className={`font-mono-num rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 ${
              item.key === "useful_domains" ? "w-72" : "w-32"
            }`}
          />
        )}
        {val !== String(item.default) && (
          <button
            type="button"
            title={`По умолчанию: ${item.default}`}
            onClick={() => onChange(item.key, String(item.default))}
            className="text-[13px] font-medium text-slate-600 hover:underline dark:text-slate-300"
          >
            Сброс
          </button>
        )}
      </div>
    </div>
  );
});

// Общие настройки/приватность — отдельная секция со своим черновиком:
// ввод в полях больше не перерисовывает список правил и каскад API.
function GeneralSettingsSection({
  general,
  busy,
  onSaveConf,
  uiPrefs,
}: {
  general: GeneralConf;
  busy: boolean;
  onSaveConf: (updates: GeneralConf) => Promise<void>;
  uiPrefs: UiPrefs;
}) {
  const [draft, setDraft] = useState(general);
  const sig = JSON.stringify(general);
  useEffect(() => {
    setDraft(general);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig]);
  const accent = getAccentClasses(uiPrefs.accentColor);

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
        <Lock className="h-4 w-4" />
        <span>Общие настройки и приватность</span>
      </div>
      <div className="mt-4 space-y-3.5">
        <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
          Часовой пояс (tz)
          <input
            type="text"
            value={draft.tz}
            onChange={(e) => setDraft({ ...draft, tz: e.target.value })}
            placeholder="Europe/Moscow (пусто = системный)"
            className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>
        <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
          Пользователь-ученик (user)
          <input
            type="text"
            value={draft.user}
            onChange={(e) => setDraft({ ...draft, user: e.target.value })}
            className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>
        <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
          Каталог проектов (projects_dir)
          <input
            type="text"
            value={draft.projects_dir}
            onChange={(e) => setDraft({ ...draft, projects_dir: e.target.value })}
            className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>
        <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
          Каталог архива года (windows_archive_dir)
          <input
            type="text"
            value={draft.windows_archive_dir}
            onChange={(e) =>
              setDraft({ ...draft, windows_archive_dir: e.target.value })
            }
            className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>

        <div className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 px-3.5 py-3 dark:border-slate-800">
          <div>
            <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              Приватность: отправлять тексты страниц внешнему ИИ
              <span className="block text-[11px] font-normal text-slate-500 dark:text-slate-400">
                Действует при ЛЮБОМ запросе к ИИ (вечерний вердикт, разбор наставника, апелляции).
              </span>
            </div>
            <div className="text-[13px] text-slate-600 dark:text-slate-400">
              Если выключено (send_page_text = false) — внешнему ИИ передаются только URL и заголовки.
            </div>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={draft.send_page_text}
            aria-label="Приватность: отправлять тексты страниц внешнему ИИ"
            onClick={() =>
              setDraft({ ...draft, send_page_text: !draft.send_page_text })
            }
            className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
              draft.send_page_text ? accent.bar : "bg-slate-300 dark:bg-slate-700"
            }`}
          >
            <span
              className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                draft.send_page_text ? "translate-x-6" : "translate-x-1"
              }`}
            />
          </button>
        </div>

        <label className="block text-[13px] font-medium text-slate-800 dark:text-slate-200">
          Исключённые домены приватности (page_text_exclude_domains)
          <input
            type="text"
            value={draft.page_text_exclude_domains}
            onChange={(e) =>
              setDraft({ ...draft, page_text_exclude_domains: e.target.value })
            }
            placeholder="mail.yandex.ru,online.sberbank.ru,vk.com"
            className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>

        <button
          type="button"
          disabled={busy}
          onClick={() => onSaveConf(draft)}
          className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-[13px] font-semibold ${accent.button}`}
        >
          <Save className="h-4 w-4" />
          Сохранить настройки
        </button>
      </div>
    </section>
  );
}

// Форма новой точки каскада — со своим состоянием: ввод API-ключа
// не перерисовывает ни список правил, ни общий чанк настроек.
function ApiEndpointForm({
  busy,
  onAdd,
}: {
  busy: boolean;
  onAdd: (payload: {
    base: string;
    key: string;
    models: string;
    retries?: string;
    wait?: string;
    timeout?: string;
  }) => Promise<boolean>;
}) {
  const [newApi, setNewApi] = useState({
    base: "",
    key: "",
    models: "",
    retries: "2",
    wait: "5",
    timeout: "30",
  });

  const handleAdd = async () => {
    if (!newApi.base.trim() || !newApi.models.trim()) return;
    const ok = await onAdd(newApi);
    if (ok) {
      setNewApi({ base: "", key: "", models: "", retries: "2", wait: "5", timeout: "30" });
    }
  };

  return (
    <div className="mt-4 space-y-2.5 border-t border-slate-100 pt-4 dark:border-slate-800">
      <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-800 dark:text-slate-200">
        <Globe className="h-4 w-4" />
        Добавить новую точку каскада
      </div>
      <input
        type="text"
        value={newApi.base}
        onChange={(e) => setNewApi({ ...newApi, base: e.target.value })}
        placeholder="Base URL (https://api.example.com/v1)"
        className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
      />
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <input
          type="password"
          value={newApi.key}
          onChange={(e) => setNewApi({ ...newApi, key: e.target.value })}
          placeholder="API-ключ"
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
        />
        <input
          type="text"
          value={newApi.models}
          onChange={(e) => setNewApi({ ...newApi, models: e.target.value })}
          placeholder="Модели через запятую"
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
        />
      </div>
      <div className="grid grid-cols-3 gap-2">
        <label className="text-xs text-slate-600 dark:text-slate-400">
          Ретраи
          <input
            type="number"
            min={0}
            value={newApi.retries}
            onChange={(e) => setNewApi({ ...newApi, retries: e.target.value })}
            className="font-mono-num mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>
        <label className="text-xs text-slate-600 dark:text-slate-400">
          Пауза (с)
          <input
            type="number"
            min={0}
            value={newApi.wait}
            onChange={(e) => setNewApi({ ...newApi, wait: e.target.value })}
            className="font-mono-num mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>
        <label className="text-xs text-slate-600 dark:text-slate-400">
          Таймаут (с)
          <input
            type="number"
            min={1}
            value={newApi.timeout}
            onChange={(e) => setNewApi({ ...newApi, timeout: e.target.value })}
            className="font-mono-num mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[13px] text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>
      </div>
      <button
        type="button"
        disabled={busy || !newApi.base.trim() || !newApi.models.trim()}
        onClick={handleAdd}
        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3.5 py-2 text-[13px] font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
      >
        <Plus className="h-4 w-4" />
        Добавить точку API
      </button>
    </div>
  );
}

export function RulesSettingsView({
  rules,
  conf,
  uiPrefs,
  busy,
  onSaveRules,
  onSaveConf,
  onTestCascade,
  onAddApiEndpoint,
  onRemoveApiEndpoint,
  onResetApiBreaker,
}: RulesSettingsViewProps) {
  const accent = getAccentClasses(uiPrefs.accentColor);
  // Локальное состояние: фильтр категории и поиск по правилам, черновики
  // значений правил и общих настроек, результаты теста каскада и форма
  // новой точки API.
  const [catFilter, setCatFilter] = useState<RuleCategory | "all">("all");
  const [search, setSearch] = useState("");
  const [draftRules, setDraftRules] = useState<Record<string, string>>({});
  const [apiResults, setApiResults] = useState<
    { n: number; base: string; model: string; ok: boolean; latency_s: number; note: string }[] | null
  >(null);
  const [testingApi, setTestingApi] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);

  // v1.8.0-ревью: rules.items/conf.general — НОВЫЕ объекты на каждом
  // опросе (каждые 5 с), поэтому эффект с такой зависимостью стирал
  // черновик правил/настроек, пока пользователь его вводил. Зависим от
  // стабильной подписи значений, а не от ссылки на объект.
  const rulesSig = JSON.stringify(
    rules.items.map((r) => [r.key, r.value]),
  );
  useEffect(() => {
    const initial: Record<string, string> = {};
    for (const r of rules.items) {
      initial[r.key] = String(r.value);
    }
    setDraftRules(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rulesSig]);

  // Ключи, у которых черновик отличается от серверного значения.
  const dirtyKeys = rules.items
    .filter((r) => draftRules[r.key] !== undefined && draftRules[r.key] !== String(r.value))
    .map((r) => r.key);

  // Правила после фильтра: категория + поиск по ключу или подписи.
  const filteredItems = rules.items.filter((item) => {
    if (catFilter !== "all" && item.category !== catFilter) return false;
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      return (
        item.key.toLowerCase().includes(q) ||
        item.label.toLowerCase().includes(q)
      );
    }
    return true;
  });

  const groups = groupRulesByCategory(filteredItems);

  // Стабильный обработчик для memo-строк правил: меняется только value
  // конкретной строки, поэтому перерисовывается одна строка, а не все.
  const handleRuleChange = useCallback((key: string, value: string) => {
    setDraftRules((prev) => ({ ...prev, [key]: value }));
  }, []);

  // Отправка на сервер только изменённых ключей (пачкой).
  const handleSaveChangedRules = async () => {
    if (dirtyKeys.length === 0) return;
    const updates: Record<string, string> = {};
    for (const k of dirtyKeys) {
      updates[k] = draftRules[k];
    }
    await onSaveRules(updates);
  };

  // Прогон всех точек каскада; сеть/500 показываются текстом, не сбоем UI.
  const handleRunApiTest = async () => {
    setTestingApi(true);
    try {
      const res = await onTestCascade();
      setApiResults(res);
      setApiError(null);
    } catch (e) {
      // v1.8.0-ревью: 500/сеть оставляли unhandled rejection без текста
      setApiResults([]);
      setApiError(
        e instanceof Error ? e.message : "Не удалось проверить каскад API",
      );
    } finally {
      setTestingApi(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Правила года: поиск, фильтр по категориям, черновики значений */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-display text-lg font-bold text-slate-900 dark:text-slate-100">
              Правила года (hranitel.conf)
            </h2>
            <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
              Все числовые пороги, интервалы проверок, XP-штрафы, предсказатель, полезные сайты и логи.
            </p>
          </div>
          <div className="flex items-center gap-3">
            {dirtyKeys.length > 0 && (
              <span className="font-mono-num text-sm font-semibold text-amber-700 dark:text-amber-400">
                Изменено: {dirtyKeys.length}
              </span>
            )}
            <button
              type="button"
              disabled={busy || dirtyKeys.length === 0}
              onClick={handleSaveChangedRules}
              className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-[13px] font-semibold disabled:opacity-40 ${accent.button}`}
            >
              <Save className="h-4 w-4" />
              Сохранить правила
            </button>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Поиск по описанию или ключу..."
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-[13px] text-slate-900 sm:w-72 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
          <button
            type="button"
            onClick={() => setCatFilter("all")}
            className={`rounded-lg px-3 py-1.5 text-[13px] font-medium ${
              catFilter === "all"
                ? accent.activeNav
                : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
            }`}
          >
            Все ({rules.items.length})
          </button>
          {(Object.keys(RULE_CATEGORY_LABELS) as RuleCategory[])
            .filter((c) => c !== "other")
            .map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setCatFilter(cat)}
                className={`rounded-lg px-3 py-1.5 text-[13px] font-medium ${
                  catFilter === cat
                    ? accent.activeNav
                    : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                }`}
              >
                {RULE_CATEGORY_LABELS[cat]}
              </button>
            ))}
        </div>

        <div className="mt-5 space-y-6">
          {groups.map((grp) => (
            <div key={grp.category} className="space-y-2">
              <div className="border-b border-slate-100 pb-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:border-slate-800 dark:text-slate-400">
                {grp.label}
              </div>
              <div className="divide-y divide-slate-100 dark:divide-slate-800">
                {grp.items.map((item) => (
                  <RuleRow
                    key={item.key}
                    item={item}
                    value={draftRules[item.key] ?? String(item.value)}
                    onChange={handleRuleChange}
                  />
                ))}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Общие настройки/приватность и каскад ИИ-судьи */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <GeneralSettingsSection
          general={conf.general}
          busy={busy}
          onSaveConf={onSaveConf}
          uiPrefs={uiPrefs}
        />

        <section className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              <Server className="h-4 w-4" />
              <span>Каскад ИИ-судьи ({conf.apiCascade.length})</span>
            </div>
            <button
              type="button"
              disabled={testingApi || conf.apiCascade.length === 0}
              onClick={handleRunApiTest}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-[13px] font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <RefreshCw className={`h-4 w-4 ${testingApi ? "animate-spin" : ""}`} />
              Проверить все API
            </button>
          </div>

          {apiError && (
            <div className="mt-3 rounded-lg border border-rose-300 bg-rose-50 px-3 py-2 text-[13px] text-rose-900 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
              {apiError}
            </div>
          )}

          {/* v1.14.3 (баг №3): точки без ключей больше не «делают вид»,
              что API есть — заметный баннер, пока ключей нет вообще */}
          {conf.apiCascade.length > 0 &&
            conf.apiCascade.every((ep) => !ep.hasKey) && (
            <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2.5 text-[13px] text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200">
              <b>Ключи API не прописаны.</b> Вечерний вердикт будет
              локальным по числам, разбор наставника и апелляции уйдут
              только при живом ключе. Впиши ключи в точки ниже (или{" "}
              <span className="font-mono-num">sudo hranitel api add …</span>).
            </div>
          )}
          {conf.apiCascade.length === 0 && (
            <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2.5 text-[13px] text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200">
              <b>Точки API не заданы.</b> Впиши первую точку каскада ниже —
              без ключей ИИ-судья работает только локально по числам.
            </div>
          )}

          {(conf.apiSticky?.base || conf.apiBreakerLeftS) && (
            <div className="mt-3 space-y-2 text-[13px]">
              {conf.apiSticky?.base && (
                <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/30 dark:text-emerald-200">
                  Последняя живая точка (приоритет 1):{" "}
                  <span className="font-mono-num font-semibold">
                    {conf.apiSticky.model} @ {conf.apiSticky.base}
                  </span>
                </div>
              )}
              {conf.apiBreakerLeftS ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200">
                  <span>
                    Автомат защиты API открыт (пауза {formatDuration(conf.apiBreakerLeftS, "human", false)})
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onResetApiBreaker()}
                    className="inline-flex items-center gap-1 rounded-md border border-amber-400 bg-white px-2.5 py-1 text-xs font-semibold text-amber-900 hover:bg-amber-100 dark:border-amber-600 dark:bg-slate-900 dark:text-amber-200"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Сбросить паузу
                  </button>
                </div>
              ) : null}
            </div>
          )}

          <div className="mt-3 space-y-2.5">
            {conf.apiCascade.map((ep) => (
              <div
                key={ep.n}
                className="rounded-lg border border-slate-200 p-3.5 text-[13px] dark:border-slate-800"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono-num truncate font-bold text-slate-900 dark:text-slate-100">
                    #{ep.n} · {ep.base}
                  </span>
                  <div className="flex shrink-0 items-center gap-2">
                    {ep.hasKey ? (
                      <span className="font-mono-num text-slate-500 dark:text-slate-400">
                        {ep.keyMasked}
                      </span>
                    ) : (
                      <span className="rounded bg-rose-100 px-1.5 py-0.5 text-[11px] font-semibold text-rose-800 dark:bg-rose-950/60 dark:text-rose-300">
                        ключ не задан
                      </span>
                    )}
                    <button
                      type="button"
                      disabled={busy}
                      title={`Удалить точку #${ep.n}`}
                      aria-label={`Удалить точку API #${ep.n}`}
                      onClick={() => onRemoveApiEndpoint(ep.n)}
                      className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600 dark:hover:bg-rose-950/40 dark:hover:text-rose-400"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </div>
                <div className="mt-1 text-slate-700 dark:text-slate-300">
                  Модели: <span className="font-mono-num">{ep.models.join(", ")}</span>
                </div>
                <div className="mt-1 font-mono-num text-slate-500 dark:text-slate-400">
                  Ретраи: {ep.retries} · пауза {ep.wait}с · таймаут {ep.timeout}с
                </div>
              </div>
            ))}
          </div>

          {apiResults && (
            <div className="mt-3 space-y-1.5 border-t border-slate-100 pt-3 dark:border-slate-800">
              {apiResults.map((r, i) => (
                <div key={i} className="flex items-center justify-between gap-2 text-[13px]">
                  <span className="flex items-center gap-1.5 truncate">
                    {r.ok ? (
                      <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                    ) : (
                      <XCircle className="h-4 w-4 shrink-0 text-rose-500" />
                    )}
                    <span className="font-mono-num truncate text-slate-900 dark:text-slate-100">
                      {r.model}
                    </span>
                  </span>
                  <span className="font-mono-num shrink-0 text-slate-600 dark:text-slate-300">
                    {r.latency_s}с · {r.note}
                  </span>
                </div>
              ))}
            </div>
          )}

          <ApiEndpointForm busy={busy} onAdd={onAddApiEndpoint} />
        </section>
      </div>
    </div>
  );
}
