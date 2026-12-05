// Юнит-тесты чистых функций из formatters.ts (node:test + assert/strict):
// форматы длительности, XP-полоски, живой тик таймеров, подписи событий
// Пульса (включая события приложений v1.12), вердикты и апелляции,
// лестница штрафа, группировка правил, фильтр логов, акценты.
import assert from "node:assert/strict";
import test from "node:test";
import {
  applyLiveTick,
  calcLadderStatus,
  filterLogLines,
  formatAppealStatusInfo,
  formatDuration,
  formatPulseEvent,
  formatVerdictInfo,
  formatXp,
  getAccentClasses,
  groupRulesByCategory,
} from "./formatters.ts";
import type { LiveStatus, RuleItem } from "../types/hranitel.ts";

test("formatDuration supports human, hhmm, minutes and showSeconds toggle", () => {
  assert.equal(formatDuration(3665, "human", true), "1ч 1м 5с");
  assert.equal(formatDuration(3665, "human", false), "1ч 1м");
  assert.equal(formatDuration(3665, "hhmm", true), "01:01:05");
  assert.equal(formatDuration(3665, "hhmm", false), "01:01");
  assert.equal(formatDuration(3665, "minutes", true), "61 мин");
});

test("formatXp computes bounded percentages cleanly", () => {
  const res = formatXp(3.5, 4.0);
  assert.equal(res.percent, 88);
  assert.equal(res.label, "3.5 / 4.0");
  const zero = formatXp(0, 4.0);
  assert.equal(zero.percent, 0);
});

test("applyLiveTick advances work_s, break_s, captcha deadline and sound timer", () => {
  const base = {
    state: "work",
    work_s: 100,
    break_s: 50,
    sound_active: true,
    sound_off: 120,
    unuseful: { s: 60, hosts: { "vk.com/feed": 60 }, clean_work_s: 40 },
    captcha: {
      pending: true,
      kind: "idle",
      id: "1",
      shown_elapsed: 10,
      deadline_in: 60,
      window_s: 300,
    },
  } as unknown as LiveStatus;

  const ticked = applyLiveTick(base, 15);
  assert.equal(ticked.work_s, 115);
  assert.equal(ticked.break_s, 50);
  assert.equal(ticked.sound_off, 105);
  assert.equal(ticked.captcha.deadline_in, 45);
  assert.equal(ticked.captcha.shown_elapsed, 25);
  // v1.8.0: чистая работа тоже тикает, пока смена идёт
  assert.equal(ticked.unuseful.clean_work_s, 55);

  const onBreak = applyLiveTick({ ...base, state: "break" }, 10);
  assert.equal(onBreak.work_s, 100);
  assert.equal(onBreak.break_s, 60);
});

test("formatPulseEvent separates title and host without concatenation", () => {
  const un = formatPulseEvent({ type: "unuseful", host: "vk.com", section: "feed", s: 60 });
  assert.equal(un.title, "Неполезный сайт");
  assert.equal(un.detail, "vk.com/feed · 60 с");
  assert.equal(un.tone, "warn");

  const cap = formatPulseEvent({ type: "captcha_shown", kind: "sudden" });
  assert.equal(cap.title, "Внезапная проверка");
  assert.equal(cap.tone, "warn");
});

// v1.13.0 (P3 могильщика Р3): подписи событий приложений — новые
// ветки журнала Web UI покрыты тестами
test("formatPulseEvent translates v1.12 app events to Russian", () => {
  const gate = formatPulseEvent({ type: "app_gate_shown", cls: "Code" });
  assert.equal(gate.title, "Плашка: это полезное приложение?");
  assert.ok(gate.detail.includes("Code"));
  assert.equal(gate.tone, "warn");

  const ok = formatPulseEvent({ type: "app_approved", cls: "Code" });
  assert.equal(ok.title, "Приложение одобрено");
  assert.equal(ok.tone, "positive");

  const denied = formatPulseEvent({ type: "app_denied", cls: "Steam" });
  assert.equal(denied.title, "Приложение помечено неполезным");
  assert.equal(denied.tone, "danger");

  const focus = formatPulseEvent({ type: "app_focus", cls: "Code", ok: true });
  assert.equal(focus.title, "Смена фокуса приложения");
  assert.ok(focus.detail.includes("работа"));
  const focusBad = formatPulseEvent({ type: "app_focus", cls: "Steam", ok: false });
  assert.equal(focusBad.tone, "warn");
});

test("formatVerdictInfo and formatAppealStatusInfo translate codes to Russian", () => {
  assert.equal(formatVerdictInfo("PASS").shortLabel, "Зачёт");
  assert.equal(formatVerdictInfo("FAIL").label, "Провал (FAIL)");
  assert.equal(formatAppealStatusInfo("accept").label, "Одобрена (амнистия)");
  assert.equal(formatAppealStatusInfo("pending").label, "На рассмотрении");
});

test("calcLadderStatus transitions through 100%, 80%, 60%, and 0%", () => {
  const t1 = calcLadderStatus(5 * 3600, 8 * 3600);
  assert.equal(t1.currentPenaltyPct, 100);
  assert.equal(t1.nextHours, 6);

  const t2 = calcLadderStatus(6.2 * 3600, 8 * 3600);
  assert.equal(t2.currentPenaltyPct, 80);
  assert.equal(t2.nextHours, 7);

  const t3 = calcLadderStatus(7.5 * 3600, 8 * 3600);
  assert.equal(t3.currentPenaltyPct, 60);

  const t4 = calcLadderStatus(8 * 3600, 8 * 3600);
  assert.equal(t4.currentPenaltyPct, 0);
});

test("groupRulesByCategory buckets rules in deterministic order", () => {
  const sample: RuleItem[] = [
    { key: "log_level", value: "debug", default: "debug", min: null, max: null, type: "select", options: ["debug", "info"], label: "Уровень", category: "logs" },
    { key: "norm_hours", value: 8, default: 8, min: 1, max: 16, type: "int", options: null, label: "Норма", category: "norm" },
  ];
  const groups = groupRulesByCategory(sample);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].category, "norm");
  assert.equal(groups[1].category, "logs");
});

test("filterLogLines filters by level and text query", () => {
  const lines = [
    "2026-11-30T10:00:00 [INFO] pulse day_start",
    "2026-11-30T10:05:00 [WARN] judge api_timeout",
    "2026-11-30T10:06:00 [ERR] agent yad_missing",
  ];
  assert.equal(filterLogLines(lines, "", "WARN").length, 1);
  assert.equal(filterLogLines(lines, "pulse", "ALL").length, 1);
  assert.equal(filterLogLines(lines, "missing", "ERR").length, 1);
});

test("getAccentClasses returns distinct styles for accents", () => {
  assert.ok(getAccentClasses("cobalt").button.includes("blue"));
  assert.ok(getAccentClasses("emerald").button.includes("emerald"));
});
