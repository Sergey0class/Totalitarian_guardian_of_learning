// Модальная «Инструкция»: Markdown с /api/docs разбирается собственным
// мини-парсером (заголовки, списки, таблицы, код, абзацы) и рисуется с
// поиском по блокам. Сторонние markdown-библиотеки не используются.
import { useDeferredValue, useEffect, useMemo, useState } from "react";
import { BookOpen, Search, X } from "lucide-react";
import { api } from "../api/client.ts";

interface DocsModalProps {
  open: boolean;
  onClose: () => void;
}

type Block =
  | { type: "h1" | "h2" | "h3"; text: string }
  | { type: "p"; text: string }
  | { type: "code"; lines: string[] }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] }
  | { type: "table"; headers: string[]; rows: string[][] };

// Построчный разбор Markdown в блоки: h1–h3, ```, таблицы, ul/ol, абзацы.
function parseMarkdown(md: string): Block[] {
  const lines = md.split(/\r?\n/);
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const ln = lines[i];
    if (!ln.trim() || ln.trim() === "---") {
      i += 1;
      continue;
    }

    if (ln.trim().startsWith("```")) {
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      i += 1;
      blocks.push({ type: "code", lines: codeLines });
      continue;
    }

    if (ln.startsWith("# ")) {
      blocks.push({ type: "h1", text: ln.slice(2).trim() });
      i += 1;
      continue;
    }
    if (ln.startsWith("## ")) {
      blocks.push({ type: "h2", text: ln.slice(3).trim() });
      i += 1;
      continue;
    }
    if (ln.startsWith("### ")) {
      blocks.push({ type: "h3", text: ln.slice(4).trim() });
      i += 1;
      continue;
    }

    if (ln.trim().startsWith("|") && i + 1 < lines.length && lines[i + 1].includes("---")) {
      const parseRow = (row: string) =>
        row
          .trim()
          .replace(/^\|/, "")
          .replace(/\|$/, "")
          .split("|")
          .map((c) => c.trim());
      const headers = parseRow(ln);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(parseRow(lines[i]));
        i += 1;
      }
      blocks.push({ type: "table", headers, rows });
      continue;
    }

    if (/^\s*[-*]\s+/.test(ln)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, "").trim());
        i += 1;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    if (/^\s*\d+\.\s+/.test(ln)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, "").trim());
        i += 1;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    const para: string[] = [ln.trim()];
    i += 1;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].startsWith("#") &&
      !lines[i].trim().startsWith("```") &&
      !lines[i].trim().startsWith("|") &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      lines[i].trim() !== "---"
    ) {
      para.push(lines[i].trim());
      i += 1;
    }
    blocks.push({ type: "p", text: para.join(" ") });
  }

  return blocks;
}

// Инлайн-разметка в тексте: `код` → <code>, **жирный** → <strong>.
function renderInline(text: string) {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("`") && part.endsWith("`")) {
      return (
        <code
          key={idx}
          className="font-mono-num rounded bg-slate-100 px-1.5 py-0.5 text-[0.9em] text-slate-900 dark:bg-slate-800 dark:text-slate-100"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={idx} className="font-semibold text-slate-900 dark:text-white">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return part;
  });
}

export function DocsModal({ open, onClose }: DocsModalProps) {
  const [content, setContent] = useState("");
  const [title, setTitle] = useState("Инструкция — Хранитель оболочки");
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");

  // Ленивая загрузка: содержимое качается при первом открытии и кэшируется.
  useEffect(() => {
    if (!open || content) return;
    setLoading(true);
    api
      .getDocs()
      .then((res) => {
        setTitle(res.title || title);
        setContent(res.content || "");
      })
      .catch((e) => {
        setContent(`Ошибка загрузки инструкции: ${e instanceof Error ? e.message : String(e)}`);
      })
      .finally(() => setLoading(false));
  }, [open, content, title]);

  // Разбор Markdown и фильтр — в useMemo: раньше парсер выполнялся на
  // каждом нажатии клавиши поиска (и на каждом тике родителя), а
  // инструкция большая — ввод в поиске подвисал (баг-лист №4).
  const deferredQuery = useDeferredValue(query);
  const blocks = useMemo(() => parseMarkdown(content), [content]);
  const q = deferredQuery.trim().toLowerCase();
  const visibleBlocks = useMemo(
    () =>
      q
        ? blocks.filter((b) => {
            if ("text" in b) return b.text.toLowerCase().includes(q);
            if ("lines" in b) return b.lines.some((l) => l.toLowerCase().includes(q));
            if ("items" in b) return b.items.some((l) => l.toLowerCase().includes(q));
            return (
              b.headers.some((h) => h.toLowerCase().includes(q)) ||
              b.rows.some((r) => r.some((c) => c.toLowerCase().includes(q)))
            );
          })
        : blocks,
    [blocks, q],
  );

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6">
      <div className="fixed inset-0 bg-slate-950/60" onClick={onClose} />
      <div className="relative z-10 flex max-h-[88vh] w-full max-w-4xl flex-col rounded-xl border border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div className="flex items-center gap-2.5">
            <BookOpen className="h-5 w-5 text-emerald-600 dark:text-emerald-400" />
            <h2 className="font-display text-base font-bold text-slate-900 dark:text-slate-100">
              {title}
            </h2>
          </div>
          <div className="flex items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Поиск по инструкции..."
                className="w-52 rounded-lg border border-slate-300 bg-white py-1.5 pl-8 pr-3 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Закрыть инструкцию"
              className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-6 py-5 text-sm leading-relaxed text-slate-700 dark:text-slate-300">
          {loading ? (
            <div className="py-12 text-center text-slate-500">Загрузка руководства...</div>
          ) : visibleBlocks.length === 0 ? (
            <div className="py-12 text-center text-slate-500">Ничего не найдено по запросу «{query}».</div>
          ) : (
            visibleBlocks.map((b, idx) => {
              if (b.type === "h1") {
                return (
                  <h1 key={idx} className="font-display text-xl font-bold text-slate-900 dark:text-white">
                    {b.text}
                  </h1>
                );
              }
              if (b.type === "h2") {
                return (
                  <h2
                    key={idx}
                    className="border-t border-slate-100 pt-4 font-display text-base font-bold text-slate-900 first:border-0 first:pt-0 dark:border-slate-800 dark:text-white"
                  >
                    {b.text}
                  </h2>
                );
              }
              if (b.type === "h3") {
                return (
                  <h3 key={idx} className="font-display text-sm font-bold text-slate-900 dark:text-slate-100">
                    {b.text}
                  </h3>
                );
              }
              if (b.type === "code") {
                return (
                  <pre
                    key={idx}
                    className="overflow-x-auto rounded-lg bg-slate-950 p-3.5 font-mono-num text-[13px] leading-relaxed text-slate-100"
                  >
                    {b.lines.join("\n")}
                  </pre>
                );
              }
              if (b.type === "ul") {
                return (
                  <ul key={idx} className="list-disc space-y-1.5 pl-5">
                    {b.items.map((it, j) => (
                      <li key={j}>{renderInline(it)}</li>
                    ))}
                  </ul>
                );
              }
              if (b.type === "ol") {
                return (
                  <ol key={idx} className="list-decimal space-y-1.5 pl-5">
                    {b.items.map((it, j) => (
                      <li key={j}>{renderInline(it)}</li>
                    ))}
                  </ol>
                );
              }
              if (b.type === "table") {
                return (
                  <div key={idx} className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                    <table className="w-full border-collapse text-left text-[13px]">
                      <thead className="bg-slate-50 text-slate-700 dark:bg-slate-800/70 dark:text-slate-200">
                        <tr>
                          {b.headers.map((h, hi) => (
                            <th key={hi} className="border-b border-slate-200 px-3 py-2 font-semibold dark:border-slate-800">
                              {renderInline(h)}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                        {b.rows.map((r, ri) => (
                          <tr key={ri}>
                            {r.map((cell, ci) => (
                              <td key={ci} className="px-3 py-2 align-top">
                                {renderInline(cell)}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                );
              }
              if (b.type === "p") {
                return <p key={idx}>{renderInline(b.text)}</p>;
              }
              return null;
            })
          )}
        </div>
      </div>
    </div>
  );
}
