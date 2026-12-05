// Чистые функции форматирования Web UI (без React): длительности, XP,
// живой тик таймеров между опросами, подписи событий Пульса/вердиктов/
// апелляций, лестница штрафа, группировка правил, фильтр логов, акцентные
// классы Tailwind. Покрыты тестами formatters.test.ts.
import type {
  AccentColor,
  LiveStatus,
  PulseEvent,
  RuleCategory,
  RuleItem,
  TimeFormatMode,
} from "../types/hranitel.ts";

// Секунды → строка по режиму: «1ч 5м 3с» (human), «01:05:03» (hhmm),
// «65 мин» (minutes); showSeconds прячет секунды.
export function formatDuration(
  secondsRaw: number | null | undefined,
  mode: TimeFormatMode = "human",
  showSeconds = true,
): string {
  const total = Math.max(0, Math.round(secondsRaw || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;

  if (mode === "minutes") {
    const mins = Math.round(total / 60);
    return `${mins} мин`;
  }

  if (mode === "hhmm") {
    const hh = String(h).padStart(2, "0");
    const mm = String(m).padStart(2, "0");
    if (showSeconds) {
      const ss = String(s).padStart(2, "0");
      return `${hh}:${mm}:${ss}`;
    }
    return `${hh}:${mm}`;
  }

  if (h > 0) {
    return showSeconds ? `${h}ч ${m}м ${s}с` : `${h}ч ${m}м`;
  }
  if (m > 0) {
    return showSeconds ? `${m}м ${s}с` : `${m}м`;
  }
  return showSeconds ? `${s}с` : "0м";
}

// ISO-время → «ЧЧ:ММ»; null → «—», непарсируемое — сырая строка.
export function formatShortClock(isoTs: string | null | undefined): string {
  if (!isoTs) return "—";
  const d = new Date(isoTs);
  if (Number.isNaN(d.getTime())) return isoTs.slice(11, 16) || isoTs;
  return d.toLocaleTimeString("ru-RU", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

// XP → значение/максимум/процент (зажат в 0..100)/подпись «3.5 / 4.0».
export function formatXp(
  val: number | null | undefined,
  maxVal: number | null | undefined,
): { value: number; max: number; percent: number; label: string } {
  const max = Math.max(0.5, Number(maxVal || 4));
  const value = Math.max(0, Number(val ?? max));
  const percent = Math.min(100, Math.round((value / max) * 100));
  return {
    value,
    max,
    percent,
    label: `${value.toFixed(1)} / ${max.toFixed(1)}`,
  };
}

// Живой тик между опросами: чистая функция, сдвигает work_s/break_s/
// clean_work_s, дедлайн и возраст капчи, таймер звука на elapsedSec.
export function applyLiveTick(status: LiveStatus, elapsedSec: number): LiveStatus {
  const delta = Math.max(0, Math.floor(elapsedSec));
  if (delta <= 0) return status;

  const nextCaptcha = { ...status.captcha };
  if (nextCaptcha.pending) {
    if (typeof nextCaptcha.deadline_in === "number") {
      nextCaptcha.deadline_in = Math.max(0, nextCaptcha.deadline_in - delta);
    }
    if (typeof nextCaptcha.shown_elapsed === "number") {
      nextCaptcha.shown_elapsed = nextCaptcha.shown_elapsed + delta;
    }
  }

  // v1.14.6 (баг-лист №4): работа тикает только под наблюдением живого
  // агента. Если агент молчит, живой хвост — неподтверждённая работа:
  // пульт не должен показывать «растущую работу», которая обнулится на
  // первом же событии (перерыв/закрытие смены).
  const agentDead = status.agent_alive === false && !status.away_work;
  const verifiedWork = status.state === "work" && !agentDead;
  // v1.14.6 (баг-лист №5): активная неполезная вкладка — таймер списания
  // тикает вместе с работой (сервис уже дал живую оценку до момента
  // опроса, здесь добавляем секунды после опроса). Чистая работа при
  // этом не растёт: работа идёт, но зачёт не увеличивается.
  const unusefulActive =
    status.state === "work" && Boolean(status.unuseful?.active);

  return {
    ...status,
    work_s: verifiedWork ? (status.work_s || 0) + delta : status.work_s,
    break_s: status.state === "break" ? (status.break_s || 0) + delta : status.break_s,
    unuseful: status.unuseful
      ? {
          ...status.unuseful,
          s: unusefulActive
            ? (status.unuseful.s || 0) + delta
            : status.unuseful.s,
          clean_work_s:
            verifiedWork && !unusefulActive
              ? Math.max(0, (status.unuseful.clean_work_s || 0) + delta)
              : status.unuseful.clean_work_s,
        }
      : status.unuseful,
    unverified_s:
      status.state === "work" && agentDead
        ? (status.unverified_s || 0) + delta
        : status.unverified_s,
    sound_off:
      status.sound_active && status.sound_off > 0
        ? Math.max(0, status.sound_off - delta)
        : status.sound_off,
    captcha: nextCaptcha,
  };
}

// Событие Пульса (type) → заголовок, деталь и тон для лент UI.
export function formatPulseEvent(ev: PulseEvent): {
  title: string;
  detail: string;
  tone: "neutral" | "positive" | "warn" | "danger";
} {
  switch (ev.type) {
    case "day_start":
      return {
        title: "Начало смены",
        detail: ev.kind === "voluntary" ? "добровольный (выходной/отпуск)" : "рабочий день",
        tone: "positive",
      };
    case "break_start":
      return { title: "Уход на перерыв", detail: "таймер работы на паузе", tone: "neutral" };
    case "break_end":
      return { title: "Возврат к работе", detail: "таймер смены продолжен", tone: "positive" };
    case "day_close":
      return {
        title: "Закрытие дня",
        detail: ev.by ? `инициатор: ${String(ev.by)}` : "смена завершена",
        tone: "neutral",
      };
    case "agent_seen":
      return { title: "Агент на связи", detail: "подтверждён ввод в сеансе", tone: "neutral" };
    case "unuseful":
      return {
        title: "Неполезный сайт",
        detail: `${ev.host || "?"}${ev.section ? "/" + String(ev.section) : ""} · ${String(ev.s || "")} с`,
        tone: "warn",
      };
    // v1.9.0: звуковой сигнальщик
    case "sound_played":
      return {
        title: "Звуковой сигнал",
        detail: String(ev.name || ev.reason || ""),
        tone: "neutral",
      };
    case "sound_loop_start":
      return {
        title: "Неприятный фон включён",
        detail: String(ev.reason || ev.name || ""),
        tone: "warn",
      };
    case "sound_loop_stop":
      return { title: "Неприятный фон выключен", detail: String(ev.name || ""), tone: "neutral" };
    // v1.10.0: нотация — жёсткий ИИ-критик по сигналу предсказателя
    case "notation":
      return {
        title: ev.ok ? "Нотация прочитана" : "Нотация сорвалась",
        detail: ev.reason ? `причина: ${String(ev.reason)}` : "жёсткий критик, робо-голос",
        tone: ev.ok ? "danger" : "neutral",
      };
    // v1.11.0: тумблер «работа не у компьютера»
    case "away_work_on":
      return {
        title: "«Работа не у компьютера» включена",
        detail: "тишина — работа, проверки не приходят",
        tone: "positive",
      };
    case "away_work_off":
      return { title: "«Работа не у компьютера» выключена", detail: "обычные правила вернулись", tone: "neutral" };
    // v1.12.0: приложения — плашка «Это полезное приложение?»
    case "app_gate_shown":
      return {
        title: "Плашка: это полезное приложение?",
        detail: `«${String(ev.cls || "?")}» ждёт ответа`,
        tone: "warn",
      };
    case "app_approved":
      return {
        title: "Приложение одобрено",
        detail: `«${String(ev.cls || "?")}» — фокус в нём считается работой`,
        tone: "positive",
      };
    case "app_denied":
      return {
        title: "Приложение помечено неполезным",
        detail: `«${String(ev.cls || "?")}» — фокус в нём списывается`,
        tone: "danger",
      };
    case "app_focus":
      return {
        title: "Смена фокуса приложения",
        detail: `${String(ev.cls || "—")}${ev.ok === true ? " · работа" : ev.ok === false ? " · неполезное" : ""}`,
        tone: ev.ok === false ? "warn" : "neutral",
      };
    case "captcha_shown":
      return {
        title: ev.kind === "sudden" ? "Внезапная проверка" : "Проверка тишины",
        detail: "ожидание ответа",
        tone: "warn",
      };
    case "captcha_ok":
      return { title: "Присутствие подтверждено", detail: "проверка пройдена", tone: "positive" };
    case "captcha_fail":
      return { title: "Проверка просрочена", detail: "время ушло в потери", tone: "danger" };
    case "predict":
      return {
        title: ev.level === "doom" ? "Прогноз: провал нормы" : "Прогноз: риск провала",
        detail: ev.message ? String(ev.message) : "",
        tone: ev.level === "doom" ? "danger" : "warn",
      };
    case "clock_jump":
      return { title: "Скачок системных часов", detail: "красный флаг целостности", tone: "danger" };
    case "wipe":
      return {
        title: "Финал оболочки",
        detail: ev.reason ? String(ev.reason) : "",
        tone: "danger",
      };
    default:
      return {
        title: ev.type,
        detail: ev.host ? String(ev.host) : ev.kind ? String(ev.kind) : "",
        tone: "neutral",
      };
  }
}

// Вердикт дня (PASS/FAIL/SKIP/NONE) → подписи и цветовой класс.
export function formatVerdictInfo(verdict: string | null | undefined): {
  label: string;
  shortLabel: string;
  toneClass: string;
} {
  switch (verdict) {
    case "PASS":
      return {
        label: "Зачёт (PASS)",
        shortLabel: "Зачёт",
        toneClass: "text-emerald-700 dark:text-emerald-400",
      };
    case "FAIL":
      return {
        label: "Провал (FAIL)",
        shortLabel: "Провал",
        toneClass: "text-rose-700 dark:text-rose-400",
      };
    case "SKIP":
      return {
        label: "Пропуск (SKIP)",
        shortLabel: "Пропуск",
        toneClass: "text-amber-700 dark:text-amber-400",
      };
    case "NONE":
      return {
        label: "Выходной (NONE)",
        shortLabel: "Отдых",
        toneClass: "text-slate-500 dark:text-slate-400",
      };
    default:
      return {
        label: "Нет вердикта",
        shortLabel: "—",
        toneClass: "text-slate-500 dark:text-slate-400",
      };
  }
}

// Статус апелляции → подпись и цветовой класс.
export function formatAppealStatusInfo(status: string | undefined): {
  label: string;
  toneClass: string;
} {
  switch (status) {
    case "accept":
      return { label: "Одобрена (амнистия)", toneClass: "text-emerald-700 dark:text-emerald-400" };
    case "reject":
      return { label: "Отклонена", toneClass: "text-rose-700 dark:text-rose-400" };
    case "pending":
      return { label: "На рассмотрении", toneClass: "text-amber-700 dark:text-amber-400" };
    case "expired":
      return { label: "Истекла", toneClass: "text-slate-500 dark:text-slate-400" };
    default:
      return { label: status || "Неизвестно", toneClass: "text-slate-600 dark:text-slate-400" };
  }
}

// Лестница смягчения штрафа: по чистым часам находит текущую ступень
// (по умолчанию 6ч→80%, 7ч→60%) и следующую цель доработки.
export function calcLadderStatus(
  workS: number,
  normS: number,
  ladder: [number, number][] = [
    [6, 80],
    [7, 60],
  ],
): {
  currentPenaltyPct: number;
  tierLabel: string;
  nextHours: number | null;
  nextPenaltyPct: number | null;
} {
  const hours = workS / 3600;
  if (workS >= normS && normS > 0) {
    return {
      currentPenaltyPct: 0,
      tierLabel: "Норма выполнена — штраф 0%",
      nextHours: null,
      nextPenaltyPct: null,
    };
  }
  const sorted = [...ladder].sort((a, b) => a[0] - b[0]);
  let pct = 100;
  let nextHours: number | null = null;
  let nextPenaltyPct: number | null = null;
  for (const [h, p] of sorted) {
    if (hours >= h) {
      pct = p;
    } else if (nextHours === null) {
      nextHours = h;
      nextPenaltyPct = p;
    }
  }
  return {
    currentPenaltyPct: pct,
    tierLabel:
      pct === 100
        ? "Полный штраф (100%)"
        : `Смягчение по лестнице (${pct}% от штрафа)`,
    nextHours,
    nextPenaltyPct,
  };
}

// Подписи категорий правил года (порядок — как в groupRulesByCategory).
// v1.14.1 (Р5, R4-7): категория «apps» — правила приложений раньше
// падали в скрытую вкладку «other» и были видны только через «Все»/поиск.
export const RULE_CATEGORY_LABELS: Record<RuleCategory, string> = {
  norm: "Норма и люфт",
  presence: "Тишина и окно",
  checks: "Лимиты проверок",
  punish: "XP и санкции",
  appeal: "Апелляции",
  cycle: "График и год",
  predict: "Предсказатель",
  sites: "Сайты: метки полезности",
  apps: "Приложения",
  logs: "Журналирование",
  other: "Прочее",
};

// Группировка правил по категориям в фиксированном порядке;
// неизвестная категория → «Прочее», пустые группы выбрасываются.
export function groupRulesByCategory(
  items: RuleItem[],
): { category: RuleCategory; label: string; items: RuleItem[] }[] {
  const order: RuleCategory[] = [
    "norm",
    "presence",
    "checks",
    "punish",
    "appeal",
    "cycle",
    "predict",
    "sites",
    "apps",
    "logs",
    "other",
  ];
  const buckets = new Map<RuleCategory, RuleItem[]>();
  for (const cat of order) buckets.set(cat, []);
  for (const item of items) {
    const cat = buckets.has(item.category) ? item.category : "other";
    buckets.get(cat)!.push(item);
  }
  return order
    .map((cat) => ({
      category: cat,
      label: RULE_CATEGORY_LABELS[cat],
      items: buckets.get(cat) || [],
    }))
    .filter((g) => g.items.length > 0);
}

// Фильтр строк лога: уровень ищется как «[LVL]» в строке, текст —
// подстрокой; оба без учёта регистра, уровень ALL пропускает всё.
export function filterLogLines(lines: string[], query: string, level: string): string[] {
  const q = query.trim().toLowerCase();
  const lvl = level.toUpperCase();
  return lines.filter((ln) => {
    if (lvl !== "ALL" && !ln.toUpperCase().includes(`[${lvl}]`)) {
      return false;
    }
    if (q && !ln.toLowerCase().includes(q)) {
      return false;
    }
    return true;
  });
}

// Tailwind-классы выбранного акцента: кнопки, текст, полосы, фокус,
// активный пункт навигации (emerald — по умолчанию).
export function getAccentClasses(accent: AccentColor): {
  button: string;
  text: string;
  bar: string;
  ring: string;
  activeNav: string;
} {
  switch (accent) {
    case "cobalt":
      return {
        button: "bg-blue-600 hover:bg-blue-700 text-white",
        text: "text-blue-600 dark:text-blue-400",
        bar: "bg-blue-600 dark:bg-blue-500",
        ring: "focus:ring-blue-500/30 focus:border-blue-500",
        activeNav: "bg-blue-600/10 text-blue-700 dark:bg-blue-500/15 dark:text-blue-300",
      };
    case "amber":
      return {
        button: "bg-amber-600 hover:bg-amber-700 text-white",
        text: "text-amber-600 dark:text-amber-400",
        bar: "bg-amber-500 dark:bg-amber-400",
        ring: "focus:ring-amber-500/30 focus:border-amber-500",
        activeNav: "bg-amber-500/12 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300",
      };
    case "crimson":
      return {
        button: "bg-rose-600 hover:bg-rose-700 text-white",
        text: "text-rose-600 dark:text-rose-400",
        bar: "bg-rose-600 dark:bg-rose-500",
        ring: "focus:ring-rose-500/30 focus:border-rose-500",
        activeNav: "bg-rose-600/10 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300",
      };
    case "slate":
      return {
        button: "bg-slate-800 hover:bg-slate-900 dark:bg-slate-200 dark:hover:bg-white dark:text-slate-900 text-white",
        text: "text-slate-700 dark:text-slate-300",
        bar: "bg-slate-700 dark:bg-slate-400",
        ring: "focus:ring-slate-500/30 focus:border-slate-500",
        activeNav: "bg-slate-500/12 text-slate-900 dark:bg-slate-400/15 dark:text-slate-100",
      };
    case "emerald":
    default:
      return {
        button: "bg-emerald-600 hover:bg-emerald-700 text-white",
        text: "text-emerald-600 dark:text-emerald-400",
        bar: "bg-emerald-600 dark:bg-emerald-500",
        ring: "focus:ring-emerald-500/30 focus:border-emerald-500",
        activeNav: "bg-emerald-600/10 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
      };
  }
}

// Состояние дня → подпись (пользовательские термины «Работа»/«Перерыв»).
export function dayStateTitle(
  state: string,
  workLabel = "Работа",
  breakLabel = "Перерыв",
): string {
  switch (state) {
    case "work":
      return workLabel;
    case "break":
      return breakLabel;
    case "closed":
      return "День закрыт";
    case "none":
    default:
      return "Смена не начата";
  }
}
