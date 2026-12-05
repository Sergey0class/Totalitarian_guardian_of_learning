// Единый JSON-клиент Web UI: все вызовы UI-сервера Хранителя. Фронт
// раздаётся тем же сервером, поэтому пути относительные. requestJson
// бросает Error с текстом data.error, если сервер ответил не ок.
import type {
  ConfPayload,
  GeneralConf,
  PageHistoryItem,
  ServiceLogsPayload,
  SiteMarksPayload,
  Snapshot,
  UiPrefs,
  XpHistoryPayload,
} from "../types/hranitel.ts";

// Общий запрос: JSON туда-обратно; ошибка сервера → исключение с его текстом.
async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  const data = (await res.json()) as T & { ok?: boolean; error?: string };
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

// Карта «метод → эндпоинт»: чтение — GET (snapshot, pages, docs, метки,
// XP-история, логи), действия и настройки — POST.
export const api = {
  // Полное состояние одним запросом (опрос из App каждые 5–60 с).
  getSnapshot: () => requestJson<Snapshot>("/api/snapshot"),
  getPages: (query = "", limit = 80) =>
    requestJson<{
      items: PageHistoryItem[];
      total: number;
      dbExists: boolean;
      error?: string;
    }>(`/api/pages?q=${encodeURIComponent(query)}&limit=${limit}`),
  getDocs: () =>
    requestJson<{ ok: boolean; title: string; content: string }>("/api/docs"),
  // Команды демону Пульса (start_day, break, back, close_day, captcha_ok,
  // set_budget, app_answer...): extra досыпается в тело рядом с cmd.
  pulseAction: (cmd: string, extra?: Record<string, unknown>) =>
    requestJson<{ ok: boolean; error?: string; [k: string]: unknown }>(
      "/api/pulse/action",
      { method: "POST", body: JSON.stringify({ cmd, ...(extra || {}) }) },
    ),
  // Настройки интерфейса: точечный патч или полный сброс ({reset: true}).
  saveUiPrefs: (patch: Partial<UiPrefs> | { reset: boolean }) =>
    requestJson<{ ok: boolean; uiPrefs: UiPrefs }>("/api/ui-prefs", {
      method: "POST",
      body: JSON.stringify(patch),
    }),
  saveRules: (updates: Record<string, string | number | boolean>) =>
    requestJson<{ ok: boolean; updated: Record<string, string> }>(
      "/api/rules/set",
      { method: "POST", body: JSON.stringify({ updates }) },
    ),
  saveConf: (updates: GeneralConf | Record<string, unknown>) =>
    requestJson<{ ok: boolean; conf: ConfPayload }>("/api/conf/set", {
      method: "POST",
      body: JSON.stringify(updates),
    }),
  testNotification: (payload?: { title?: string; message?: string; severity?: string }) =>
    requestJson<{
      ok: boolean;
      sound?: { ok: boolean; error?: string } | null;
      [k: string]: unknown;
    }>("/api/notifications/test", {
      method: "POST",
      body: JSON.stringify(payload || {}),
    }),
  // v1.14.4 (баг-репорт №12): «Скачать логи» — архив собирает сервер
  // (включая привилегированные файлы), ключи API замазаны. Отдельный
  // blob-запрос: ответ — zip, не JSON.
  exportLogs: async (): Promise<string> => {
    const res = await fetch("/api/logs/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const data = (await res.json()) as { error?: string };
        if (data.error) msg = data.error;
      } catch {
        /* тело не JSON — оставляем статус */
      }
      throw new Error(msg);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    const cd = res.headers.get("Content-Disposition") || "";
    const m = /filename="?([^";]+)"?/.exec(cd);
    a.download = m?.[1] || `hranitel-logs-${Date.now()}.zip`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    return a.download;
  },
  // Уведомления: тестовое и отметки о прочтении.
  markAllRead: () =>
    requestJson<{ ok: boolean }>("/api/notifications/read-all", {
      method: "POST",
      body: JSON.stringify({}),
    }),
  markRead: (ids: string[]) =>
    requestJson<{ ok: boolean; count: number }>("/api/notifications/read", {
      method: "POST",
      body: JSON.stringify({ ids }),
    }),
  // Метки полезности сайтов (просмотр/правка из журнала).
  getSiteMarks: () =>
    requestJson<SiteMarksPayload>("/api/site-marks"),
  setSiteMark: (host: string, section: string, useful: boolean) =>
    requestJson<{ ok: boolean; error?: string }>("/api/site-marks/set", {
      method: "POST",
      body: JSON.stringify({ host, section, useful }),
    }),
  getXpHistory: () => requestJson<XpHistoryPayload>("/api/xp-history"),
  getServiceLogs: (unit: string, limit = 200) =>
    requestJson<ServiceLogsPayload>(
      `/api/service-logs?unit=${encodeURIComponent(unit)}&limit=${limit}`,
    ),
  launchBrowser: () =>
    requestJson<{ ok: boolean; error?: string; browser?: string }>(
      "/api/browser/launch",
      { method: "POST", body: JSON.stringify({}) },
    ),
  changeSchedule: (work_days: number, rest_days: number) =>
    requestJson<{ ok: boolean; error?: string }>("/api/schedule", {
      method: "POST",
      body: JSON.stringify({ work_days, rest_days }),
    }),
  takeVacation: (days: number) =>
    requestJson<{ ok: boolean; error?: string }>("/api/vacation", {
      method: "POST",
      body: JSON.stringify({ days }),
    }),
  submitAppeal: (date: string, text: string) =>
    requestJson<{ ok: boolean; error?: string }>("/api/appeal", {
      method: "POST",
      body: JSON.stringify({ date, text }),
    }),
  runEvening: (date?: string, analysis = false) =>
    requestJson<{ ok: boolean }>("/api/evening", {
      method: "POST",
      body: JSON.stringify({ date, analysis }),
    }),
  runSummary: (period: string) =>
    requestJson<{ ok: boolean; content: string; path: string }>("/api/summary", {
      method: "POST",
      body: JSON.stringify({ period }),
    }),
  // Каскад ИИ-судьи: прогон всех точек, добавление/удаление, сброс
  // автомата защиты (ключи приходят замаскированными).
  testApiCascade: () =>
    requestJson<{
      ok: boolean;
      results: { n: number; base: string; model: string; ok: boolean; latency_s: number; note: string }[];
    }>("/api/api-cascade/test", { method: "POST", body: JSON.stringify({}) }),
  addApiEndpoint: (payload: {
    base: string;
    key: string;
    models: string;
    retries?: string;
    wait?: string;
    timeout?: string;
  }) =>
    requestJson<{ ok: boolean; conf: ConfPayload }>("/api/api-cascade/add", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeApiEndpoint: (n: number) =>
    requestJson<{ ok: boolean; conf: ConfPayload }>("/api/api-cascade/remove", {
      method: "POST",
      body: JSON.stringify({ n }),
    }),
  resetApiBreaker: () =>
    requestJson<{ ok: boolean; conf: ConfPayload }>(
      "/api/api-cascade/reset-breaker",
      { method: "POST", body: JSON.stringify({}) },
    ),
  initYear: (payload: {
    year_start: string;
    work_days: number;
    rest_days: number;
    loss_budget_minutes: number;
    windows_archive_dir?: string;
  }) =>
    requestJson<{ ok: boolean }>("/api/init", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
