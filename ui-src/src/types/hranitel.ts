// Типы домена Web UI Хранителя — один к одному с JSON UI-сервера.
// Поля статусов приходят в snake_case (work_s, norm_s...), настройки
// интерфейса (UiPrefs) — в camelCase; главные входы: Snapshot (ответ
// /api/snapshot) и LiveStatus (его поле status).
export type ThemeMode = "light" | "dark";
export type AccentColor = "emerald" | "cobalt" | "amber" | "crimson" | "slate";
export type DensityMode = "comfortable" | "compact";
export type FontScale = "normal" | "large";
export type TimeFormatMode = "human" | "hhmm" | "minutes";
export type XpDisplayMode = "bars" | "numeric" | "both";
export type RefreshIntervalSec = 5 | 10 | 30 | 60;

// Шесть экранов Web UI (порядок — как в NAV_ITEMS сайдбара).
export type NavTab =
  | "dashboard"
  | "visual"
  | "rules"
  | "journal"
  | "calendar"
  | "diagnostics";

export interface CustomLabels {
  appTitle: string;
  workLabel: string;
  breakLabel: string;
}

export interface VisibleWidgets {
  xpBars: boolean;
  dayTimer: boolean;
  predictor: boolean;
  xpHistory: boolean;
  unusefulSites: boolean;
  telemetry: boolean;
  ladder: boolean;
  calendarCycle: boolean;
  activityTop: boolean;
  recentEvents: boolean;
}

export interface NotificationPrefs {
  enabled: boolean;
  soundEnabled: boolean;
  desktopNotify: boolean;
  presenceCheckAlert: boolean;
  predictRiskAlert: boolean;
  predictDoomAlert: boolean;
  soundMuteAlert: boolean;
  eveningVerdictAlert: boolean;
  telemetryWarnAlert: boolean;
  // v1.8.0: toastDurationSec УДАЛЁН — уведомления не исчезают сами
  // никогда, закрытие только вручную (решение владельца)
}

// Настройки внешнего вида и поведения Web UI (GET/POST /api/ui-prefs).
export interface UiPrefs {
  theme: ThemeMode;
  accentColor: AccentColor;
  density: DensityMode;
  fontScale?: FontScale;
  refreshIntervalSec: RefreshIntervalSec;
  timeFormat: TimeFormatMode;
  xpDisplayMode: XpDisplayMode;
  showSeconds: boolean;
  customLabels: CustomLabels;
  visibleWidgets: VisibleWidgets;
  notifications: NotificationPrefs;
}

// Состояние капчи присутствия: pending + дедлайн (deadline_in, секунды).
export interface CaptchaStatus {
  pending: boolean;
  kind: "idle" | "sudden" | null;
  id: string | null;
  shown_elapsed: number | null;
  deadline_in: number | null;
  window_s: number;
  shown_count?: number;
}

export interface PredictStatus {
  level: "risk" | "doom" | "late_start";
  notice_id: number;
  message: string;
}

export interface UnusefulStatus {
  s: number;
  hosts: Record<string, number>;
  clean_work_s: number;
  /** v1.14.6: активная неполезная вкладка/приложение — таймер тикает */
  active?: boolean;
  /** интервал бита (с), для живой оценки между опросами */
  beat_s?: number;
}

export interface AppealRecord {
  date: string;
  text: string;
  status: "accept" | "reject" | "pending" | "expired";
  reason?: string;
  last_note?: string;
  ts?: string;
}

export interface PunishDetailEntry {
  verdict?: string;
  xp_delta?: number;
  xp_before?: number;
  ladder_pct?: number;
  work_s?: number;
}

// Живой статус дня (поле status снимка): таймеры, потери, капча,
// предсказатель, XP, отпуска, санкции — всё, что видит пульт.
export interface LiveStatus {
  date: string;
  state: "none" | "work" | "break" | "closed";
  kind: string;
  source?: string;
  year_start: string | null;
  schedule: [number, number];
  loss_budget_minutes: number;
  loss_budget_pending?: {
    value: number;
    effective_at: string;
  } | null;
  agent_alive: boolean;
  cycle: string;
  year_day: number | null;
  year_total: number;
  work_s: number;
  break_s: number;
  loss_s: number;
  loss_reasons: Record<string, number>;
  loss_budget_s: number;
  norm_s: number;
  captcha: CaptchaStatus;
  predict: PredictStatus | null;
  clock_jumps: unknown[];
  unuseful: UnusefulStatus;
  shift_not_started: boolean;
  unverified_s: number;
  /** v1.14.6: «работа не у компьютера» — тишина считается работой */
  away_work?: boolean;
  afk_active?: boolean;
  strict_left: number;
  penalty_day: boolean;
  penalty_for_date?: string | null;
  sound_off: number;
  sound_active: boolean;
  sound_off_reason?: string | null;
  xp_norm: number;
  xp_skip: number;
  xp_norm_start: number;
  xp_skip_start: number;
  skips_year: number;
  fails_year: number;
  vacation_balance: number;
  vacation_days_taken: number;
  vacation_active: boolean;
  vacation_from?: string | null;
  vacation_until?: string | null;
  worked_days_total: number;
  schedule_change_allowed: boolean;
  work_days_on_schedule: number;
  schedule_cooldown_workdays: number;
  appeals_used: number;
  appeals_quota: number;
  appeals_log: AppealRecord[];
  wipe_hold?: { expires?: string; reason?: string } | null;
  os_lockdown?: boolean;
  lockdown_reason?: string | null;
  day_events_count?: number;
}

export type RuleCategory =
  | "norm"
  | "presence"
  | "checks"
  | "punish"
  | "appeal"
  | "cycle"
  | "predict"
  | "sites"
  | "apps"
  | "logs"
  | "other";

export interface RuleItem {
  key: string;
  value: string | number | boolean;
  default: string | number | boolean;
  min: number | string | null;
  max: number | string | null;
  type: "boolean" | "int" | "float" | "toggle" | "select" | "string";
  options: string[] | null;
  label: string;
  category: RuleCategory;
}

// Правила года (поле rules снимка): значения + вычисленное — норма,
// лестница штрафа, список полезных доменов.
export interface RulesPayload {
  items: RuleItem[];
  computed: {
    norm_s: number;
    ladder: [number, number][];
    useful_list: string[];
  };
}

export interface GeneralConf {
  tz: string;
  projects_dir: string;
  windows_archive_dir: string;
  user: string;
  send_page_text: boolean;
  page_text_exclude_domains: string;
}

export interface ApiEndpointInfo {
  n: number;
  base: string;
  keyMasked: string;
  hasKey: boolean;
  models: string[];
  retries: number;
  wait: number;
  timeout: number;
}

// Общая конфигурация и каскад ИИ-API: ключи замаскированы, sticky —
// последняя живая точка, breaker — пауза автомата защиты.
export interface ConfPayload {
  general: GeneralConf;
  apiCascade: ApiEndpointInfo[];
  apiSticky: { base?: string; model?: string; ts?: string } | null;
  apiBreakerLeftS: number | null;
}

// Уведомление: severity задаёт тон карточки, read — счётчик колокольчика.
export interface NotificationItem {
  id: string;
  ts: string;
  kind: string;
  severity: "info" | "success" | "warn" | "error";
  title: string;
  message: string;
  read: boolean;
}

export interface CalendarCell {
  date: string;
  weekday: number;
  type: string;
  isToday: boolean;
  isPast: boolean;
  penalty: boolean;
  verdict: string | null;
}

// Календарь цикла: дни года, журнал якорей расписания, отпуск.
export interface CalendarPayload {
  days: CalendarCell[];
  anchor_log: {
    from: string;
    anchor: string;
    schedule: { work_days: number; rest_days: number };
  }[];
  schedule: [number, number];
  year_start: string | null;
  vacation_from: string | null;
  vacation_until: string | null;
  vacation_balance: number;
  vacation_days_taken: number;
}

// Метрики дня из отчёта: таймеры, телеметрия, капчи, топы приложений
// и доменов (топы приходят и парой [имя, секунды], и объектом).
export interface DayMetrics {
  date?: string;
  generated_at?: string;
  norm_s?: number;
  work_s?: number;
  break_s?: number;
  loss_s?: number;
  loss_budget_s?: number;
  loss_reasons?: Record<string, number>;
  penalty_day?: boolean;
  breaks_count?: number;
  unverified_s?: number;
  unuseful_s?: number;
  unuseful_hosts?: Record<string, number>;
  clean_work_s?: number;
  bash_commands?: number;
  ipython_commands?: number;
  git_commits?: number;
  files_changed?: number;
  keys?: number;
  clicks?: number;
  keys_pressed?: number;
  mouse_clicks?: number;
  captcha?: {
    idle_shown?: number;
    sudden_shown?: number;
    ok?: number;
    fail?: number;
    forgiven_min?: number;
  };
  predicts?: { ts: string; level: string }[];
  clock_jumps?: unknown[];
  top_apps?: ([string, number] | { app: string; seconds: number })[];
  top_domains?: ([string, number] | { domain: string; seconds: number; title?: string })[];
  telemetry_audit?: Record<string, string>;
  telemetry?: {
    sources?: Record<string, boolean>;
    sources_detail?: Record<string, { ok?: boolean; reason?: string }>;
    watchers_present?: Record<string, boolean>;
    aw_reachable?: boolean;
    pages_db?: boolean;
    ext_seen_age_s?: number | null;
    counts?: {
      pulse_events?: number;
      aw_watchers?: Record<string, number>;
      pages?: number;
    };
    warnings?: string[];
    notes?: string[];
  };
  time_integrity?: {
    chrony_system_time?: string;
    chrony_leap?: string;
    http_date_diff_s?: number | null;
    audit_time_change_lines?: number | null;
    [key: string]: unknown;
  };
}

export interface JournalDayEntry {
  date: string;
  metrics: DayMetrics;
  pages: { url: string; title: string; domain?: string; ts?: string; incognito?: boolean; text?: string }[];
  verdict: {
    date: string;
    verdict: "PASS" | "FAIL" | "SKIP" | "NONE";
    reason: string;
    ts?: string;
    source?: string;
    judge_wall?: string;
    punishment?: { actions?: string[] };
    api?: { status?: string; endpoint?: string; model?: string };
  } | null;
  markdown: string;
}

export interface AppealableDay {
  date: string;
  canAppeal: boolean;
  note: string;
  reason: string;
  existing: AppealRecord | null;
}

// Журнал (поле journal снимка): дни с вердиктами и отчётами,
// апелляции, детали штрафов, сводки периодов.
export interface JournalPayload {
  days: JournalDayEntry[];
  appealsLog: AppealRecord[];
  appealableDays: AppealableDay[];
  punishDetail?: Record<string, PunishDetailEntry>;
  summaries: { file: string; content: string }[];
}

// Запись из базы посещённых страниц pages.db (/api/pages).
export interface PageHistoryItem {
  id: number;
  ts: string;
  url: string;
  title: string;
  snippet: string;
  incognito: boolean;
  domain: string;
}

export interface YearCheckPayload {
  year_day: number | null;
  year_total: number;
  days_left: number | null;
  stage: "not_started" | "ok" | "warning" | "due";
  archive_dir: string;
  archive_ok: boolean;
  archive_note: string;
  real_wipe: boolean;
  os_lockdown: boolean;
  lockdown_reason?: string | null;
  wipe_marker?: {
    mode?: string;
    status?: string;
    reason?: string;
    date?: string;
    note?: string;
  } | null;
}

export interface DoctorCheck {
  name: string;
  ok: boolean;
  detail: string;
  hint?: string;
}

export interface DoctorPayload {
  checks: DoctorCheck[];
  passed: number;
  total: number;
  isWsl: boolean;
}

export interface PulseEvent {
  type: string;
  wall?: string;
  mono?: number;
  kind?: string;
  host?: string;
  section?: string;
  level?: string;
  message?: string;
  [key: string]: unknown;
}

export interface SiteMark {
  host: string;
  section: string;
  useful: boolean;
  source: string;
  first_ts: string;
  last_ts: string;
}

export interface SiteMarksPayload {
  ok: boolean;
  marks: SiteMark[];
  whitelist: string[];
  error?: string | null;
}

export interface XpHistoryPoint {
  date: string;
  verdict?: string;
  delta: number;
  xp: number;
  appeal?: string | null;
}

export interface XpHistoryPayload {
  ok: boolean;
  start: number;
  current: number;
  points: XpHistoryPoint[];
}

export interface ServiceLogsPayload {
  ok: boolean;
  unit: string;
  lines: string[];
  note?: string;
  error?: string;
}

export interface LogsPayload {
  pulseEvents: PulseEvent[];
  componentLogs: Record<string, string[]>;
  apiIncidents?: string[];
}

// Ответ /api/snapshot: всё состояние Хранителя одним куском.
export interface Snapshot {
  status: LiveStatus;
  rules: RulesPayload;
  conf: ConfPayload;
  uiPrefs: UiPrefs;
  notifications: NotificationItem[];
  calendar: CalendarPayload;
  journal: JournalPayload;
  todayReport: JournalDayEntry | null;
  doctor: DoctorPayload;
  yearCheck?: YearCheckPayload;
  logs: LogsPayload;
}
