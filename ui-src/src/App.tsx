// Каркас Web UI Хранителя: держит снимок состояния (snapshot) и переопрос
// его по таймеру (api.getSnapshot, интервал uiPrefs.refreshIntervalSec,
// 5–60 с). Экраны переключаются локальным state activeTab без URL-роутера:
// Пульт дня / Визуал / Правила / Журнал / Календарь / Диагностика. Все
// действия идут через api.* (client.ts); новые уведомления — тосты без
// автоскрытия. Живые таймеры между опросами экстраполирует applyLiveTick.
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api/client.ts";
import { CalendarView } from "./components/CalendarView.tsx";
import { DashboardView } from "./components/DashboardView.tsx";
import { DiagnosticsView } from "./components/DiagnosticsView.tsx";
import { DocsModal } from "./components/DocsModal.tsx";
import { JournalView } from "./components/JournalView.tsx";
import {
  CaptchaModal,
  NotificationDrawer,
  ShiftNotStartedBanner,
  ToastStack,
  type LiveToast,
} from "./components/NotificationCenter.tsx";
import { RulesSettingsView } from "./components/RulesSettingsView.tsx";
import { Sidebar } from "./components/Sidebar.tsx";
import { TopBar } from "./components/TopBar.tsx";
import { VisualSettingsView } from "./components/VisualSettingsView.tsx";
import type { NavTab, Snapshot, UiPrefs } from "./types/hranitel.ts";

// v1.14.3 (баг №7): активная вкладка живёт в localStorage — перезагрузка
// страницы (F5) больше не сбрасывает на «Пульт дня». Первый запуск без
// записи — как раньше, «Пульт дня».
const TAB_STORAGE_KEY = "hranitel.ui.activeTab";
const NAV_TABS: NavTab[] = [
  "dashboard",
  "visual",
  "rules",
  "journal",
  "calendar",
  "diagnostics",
];
function loadStoredTab(): NavTab {
  try {
    const v = localStorage.getItem(TAB_STORAGE_KEY) as NavTab | null;
    if (v && NAV_TABS.includes(v)) return v;
  } catch {
    // localStorage недоступен (приватный режим) — молча дефолт
  }
  return "dashboard";
}
function storeTab(tab: NavTab) {
  try {
    localStorage.setItem(TAB_STORAGE_KEY, tab);
  } catch {
    // недоступен — переживаем, вкладка просто не запомнится
  }
}

export default function App() {
  // Ключевое состояние: снимок с сервера, активная вкладка, флаги занятости/
  // ошибок/панелей, тосты и секунды с последнего опроса (для живых таймеров).
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  // v1.14.3 (баг №7): старт — с сохранённой вкладки; клик — пишется в localStorage
  const [activeTab, setActiveTabState] = useState<NavTab>(loadStoredTab);
  const setActiveTab = (tab: NavTab) => {
    setActiveTabState(tab);
    storeTab(tab);
  };
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [docsOpen, setDocsOpen] = useState(false);
  const [toasts, setToasts] = useState<LiveToast[]>([]);
  // id показанных уведомлений (не тостить повторно) и признак первого опроса.
  const seenNotifIds = useRef<Set<string>>(new Set());
  const firstLoad = useRef(true);

  // v1.8.0 (решение владельца): уведомления НЕ исчезают сами никогда —
  // ни через 8 секунд, ни через минуту. Только крестик у каждого
  // и «Закрыть всё» (появляется с двух открытых).
  const pushToast = useCallback((toast: Omit<LiveToast, "id">) => {
    const id = `t-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    // v1.8.0-ревью: slice(-5) молча выбрасывал старые уведомления —
    // это автоскрытие, запрещённое решением владельца. Стек растёт,
    // пока пользователь не закроет крестиком/«Закрыть всё».
    setToasts((prev) => [...prev, { ...toast, id }]);
  }, []);

  // Загрузка /api/snapshot: при первом опросе лишь запоминаем id уведомлений,
  // дальше каждое новое (если уведомления включены) показываем тостом.
  const loadSnapshot = useCallback(async () => {
    try {
      const data = await api.getSnapshot();
      setSnapshot(data);
      setErrorMsg(null);

      const notifPrefs = data.uiPrefs.notifications;
      if (firstLoad.current) {
        for (const n of data.notifications) {
          seenNotifIds.current.add(n.id);
        }
        firstLoad.current = false;
      } else if (notifPrefs.enabled) {
        const fresh = data.notifications.filter(
          (n) => !seenNotifIds.current.has(n.id),
        );
        for (const n of fresh) {
          seenNotifIds.current.add(n.id);
          pushToast({
            title: n.title,
            message: n.message,
            severity: n.severity,
            notifId: n.id,
          });
        }
      }
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : "Ошибка загрузки данных");
    }
  }, [pushToast]);

  // Первая загрузка при монтировании.
  useEffect(() => {
    loadSnapshot();
  }, [loadSnapshot]);

  // Переопрос по настройке пользователя: 5/10/30/60 с (по умолчанию 5).
  const refreshSec = snapshot?.uiPrefs.refreshIntervalSec || 5;
  useEffect(() => {
    const timer = window.setInterval(loadSnapshot, refreshSec * 1000);
    return () => window.clearInterval(timer);
  }, [loadSnapshot, refreshSec]);

  // Секундный тик больше НЕ живёт в App (v1.14.6, баг-лист №4): раньше
  // каждая секунда перерисовывала всё дерево, включая тяжёлые экраны
  // настроек и инструкцию. Живые секунды теперь получают только те
  // компоненты, которым они нужны (useLiveStatus в TopBar, Sidebar,
  // DashboardView и CaptchaModal).

  // Настройки внешнего вида: классы dark/ui-font-large и акцент — на <html>,
  // пользовательское название — в заголовок вкладки.
  useEffect(() => {
    if (!snapshot) return;
    const isDark = snapshot.uiPrefs.theme === "dark";
    const isLarge = snapshot.uiPrefs.fontScale === "large";
    document.documentElement.classList.toggle("dark", isDark);
    document.documentElement.classList.toggle("ui-font-large", isLarge);
    document.documentElement.setAttribute(
      "data-accent",
      snapshot.uiPrefs.accentColor,
    );
    document.title = `${snapshot.uiPrefs.customLabels.appTitle || "Хранитель оболочки"} — Панель`;
  }, [snapshot]);

  // Обёртка любого действия: busy на время самого запроса, ошибка — в errorMsg и
  // тост, успех — опциональный тост; после — переснимок В ФОНЕ.
  // v1.14.3 (баг №4): раньше await loadSnapshot() держал busy (и вместе с
  // ним все кнопки) до конца полного переснимка — на WSL это секунды
  // (systemctl-пробы доктора в снимке); клик «добавить/удалить API»
  // подвисал весь UI. Теперь кнопка отвечает сразу, снимок догоняет.
  const runAction = async (fn: () => Promise<unknown>, successToast?: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await fn();
      if (successToast && snapshot?.uiPrefs.notifications.enabled) {
        pushToast({ title: "Выполнено", message: successToast, severity: "success" });
      }
      void loadSnapshot();
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Ошибка выполнения";
      setErrorMsg(msg);
      pushToast({ title: "Ошибка", message: msg, severity: "error" });
    } finally {
      setBusy(false);
    }
  };

  // v1.8.0-ревью: вариант, который сообщает успех — нужен формам, где
  // поле нельзя очищать при отказе сервера (апелляция, добавление API).
  const runActionOk = async (
    fn: () => Promise<unknown>,
    successToast?: string,
  ): Promise<boolean> => {
    let ok = false;
    await runAction(async () => {
      await fn();
      ok = true;
    }, successToast);
    return ok;
  };

  // Сохранение настроек UI (POST /api/ui-prefs): свежий uiPrefs приходит
  // в ответе и сразу подменяется в снимке.
  const handleSavePrefs = (patch: Partial<UiPrefs> | { reset: boolean }) =>
    runAction(async () => {
      const res = await api.saveUiPrefs(patch);
      setSnapshot((prev) => (prev ? { ...prev, uiPrefs: res.uiPrefs } : prev));
    });

  // До первого снимка — только экран загрузки/ошибки.
  if (!snapshot) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-600 dark:bg-slate-950 dark:text-slate-400">
        {errorMsg ? (
          <div className="rounded-lg border border-rose-300 bg-rose-50 px-4 py-3 text-rose-800">
            {errorMsg}
          </div>
        ) : (
          "Загрузка состояния Хранителя..."
        )}
      </div>
    );
  }

  // Непрочитанные уведомления — бейджи колокольчика и сайдбара.
  const unreadCount = snapshot.notifications.filter((n) => !n.read).length;

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      {/* Навигация: статичная слева на десктопе, выезжающая на мобиле */}
      <Sidebar
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        status={snapshot.status}
        uiPrefs={snapshot.uiPrefs}
        unreadCount={unreadCount}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        onOpenDocs={() => setDocsOpen(true)}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Шапка: заголовок вкладки, сводка дня, служебные кнопки */}
        <TopBar
          activeTab={activeTab}
          status={snapshot.status}
          uiPrefs={snapshot.uiPrefs}
          unreadCount={unreadCount}
          busy={busy}
          onOpenMobile={() => setMobileOpen(true)}
          onPulseAction={(cmd) =>
            runAction(() => api.pulseAction(cmd))
          }
          onToggleTheme={() =>
            handleSavePrefs({
              theme: snapshot.uiPrefs.theme === "dark" ? "light" : "dark",
            })
          }
          onOpenNotifications={() => setNotifOpen(true)}
          onRefresh={loadSnapshot}
          onLaunchBrowser={() =>
            runAction(() => api.launchBrowser(), "Браузер открывается")
          }
        />

        {/* v1.8.0: предупреждение «Смена не начата» — только в рабочие
            дни цикла; исчезает после старта любым способом */}
        <ShiftNotStartedBanner
          status={snapshot.status}
          busy={busy}
          onStart={() =>
            runAction(() => api.pulseAction("start_day"), "Смена начата")
          }
        />

        {errorMsg && (
          <div className="mx-4 mt-4 rounded-lg border border-rose-300 bg-rose-50 px-4 py-3 text-[13px] text-rose-900 sm:mx-6 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        {/* Экраны: показывается тот, чей activeTab; данные и колбэки — пропсами */}
        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6">
          {activeTab === "dashboard" && (
            <DashboardView
              snapshot={snapshot}
              busy={busy}
              onPulseAction={(cmd, extra) =>
                runAction(() => api.pulseAction(cmd, extra))
              }
              onInitYear={(payload) =>
                runAction(
                  () => api.initYear(payload),
                  "Учебный год инициализирован",
                )
              }
              onOpenVisualSettings={() => setActiveTab("visual")}
            />
          )}

          {activeTab === "visual" && (
            <VisualSettingsView
              uiPrefs={snapshot.uiPrefs}
              busy={busy}
              onSavePrefs={handleSavePrefs}
              onSendTestNotification={() =>
                // v1.14.4 (баг-репорт №11): теперь тест ЗВУЧИТ — в ответе
                // есть результат воспроизведения, уведомление честно
                // скажет, прозвучал ли сигнал и почему нет
                runAction(() => api.testNotification(),
                  "Тестовое уведомление + звук отправлены")
              }
            />
          )}

          {activeTab === "rules" && (
            <RulesSettingsView
              rules={snapshot.rules}
              conf={snapshot.conf}
              uiPrefs={snapshot.uiPrefs}
              busy={busy}
              onSaveRules={(updates) =>
                runAction(() => api.saveRules(updates), "Правила сохранены")
              }
              onSaveConf={(updates) =>
                runAction(() => api.saveConf(updates), "Конфигурация обновлена")
              }
              onTestCascade={async () => {
                const res = await api.testApiCascade();
                return res.results;
              }}
              onAddApiEndpoint={(payload) =>
                runActionOk(
                  () => api.addApiEndpoint(payload),
                  "Точка API добавлена",
                )
              }
              onRemoveApiEndpoint={(n) =>
                runAction(
                  () => api.removeApiEndpoint(n),
                  `Точка API #${n} удалена`,
                )
              }
              onResetApiBreaker={() =>
                runAction(
                  () => api.resetApiBreaker(),
                  "Автомат защиты API сброшен",
                )
              }
            />
          )}

          {activeTab === "journal" && (
            <JournalView
              journal={snapshot.journal}
              status={snapshot.status}
              uiPrefs={snapshot.uiPrefs}
              busy={busy}
              onRunEvening={(date, analysis) =>
                // v1.14.4 (баг-репорт №0): вечер идёт в фоне — вердикт и
                // разбор наставника придут уведомлением (паровозик 60 с)
                runAction(() => api.runEvening(date, analysis),
                  "Вечер запущен — вердикт и разбор придут уведомлением")
              }
              onSubmitAppeal={(date, text) =>
                runActionOk(
                  () => api.submitAppeal(date, text),
                  "Апелляция отправлена",
                )
              }
              onRunSummary={(period) =>
                runAction(
                  () => api.runSummary(period),
                  `Сводка (${period}) сформирована`,
                )
              }
            />
          )}

          {activeTab === "calendar" && (
            <CalendarView
              calendar={snapshot.calendar}
              status={snapshot.status}
              uiPrefs={snapshot.uiPrefs}
              yearCheck={snapshot.yearCheck}
              busy={busy}
              onChangeSchedule={(w, r) =>
                runAction(() => api.changeSchedule(w, r), "График обновлён")
              }
              onTakeVacation={(days) =>
                runAction(() => api.takeVacation(days), "Отпуск оформлен")
              }
            />
          )}

          {activeTab === "diagnostics" && (
            <DiagnosticsView
              doctor={snapshot.doctor}
              logs={snapshot.logs}
            />
          )}
        </main>
      </div>

      {/* v1.8.0: капча — окно ПО ЦЕНТРУ с затемнением и обратным
          отсчётом (решение владельца), не баннер под шапкой */}
      <CaptchaModal
        status={snapshot.status}
        busy={busy}
        onConfirm={() =>
          runAction(
            () => api.pulseAction("captcha_ok"),
            "Присутствие подтверждено",
          )
        }
      />

      {/* Центр уведомлений (drawer): полный список, «Прочитать все», тест */}
      <NotificationDrawer
        open={notifOpen}
        notifications={snapshot.notifications}
        uiPrefs={snapshot.uiPrefs}
        onClose={() => setNotifOpen(false)}
        onMarkAllRead={() => runAction(() => api.markAllRead())}
        onSendTest={() => runAction(() => api.testNotification(),
          "Тестовое уведомление + звук отправлены")}
      />

      {/* Модальная инструкция (тянется с /api/docs) */}
      <DocsModal open={docsOpen} onClose={() => setDocsOpen(false)} />

      {/* Стек живых тостов поверх всего; закрытие помечает прочитанным */}
      <ToastStack
        toasts={toasts}
        onDismiss={(id) => {
          const toast = toasts.find((x) => x.id === id);
          setToasts((prev) => prev.filter((x) => x.id !== id));
          // v1.8.0-ревью: крестик закрывал карточку, но не помечал
          // уведомление прочитанным — бейдж на колокольчике висел.
          if (toast?.notifId) {
            api.markRead([toast.notifId]).catch(() => {});
          }
        }}
        onCloseAll={() => {
          const ids = toasts
            .map((x) => x.notifId)
            .filter((x): x is string => Boolean(x));
          setToasts([]);
          if (ids.length) api.markRead(ids).catch(() => {});
        }}
      />
    </div>
  );
}
