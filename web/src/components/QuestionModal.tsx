import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Check, CircleHelp, Monitor, Send } from "lucide-react";
import type { PendingQuestionItem } from "../types";
import { useI18n } from "../lib/i18n";

interface QuestionModalProps {
  questions: PendingQuestionItem[];
  onSubmit: (
    questionId: string,
    answers: Record<string, string[]>,
    cancelled?: boolean
  ) => Promise<void>;
}

const OTHER_SENTINEL = "__OTHER__";

function splitRecommendedPrefix(label: string): { text: string; recommended: boolean } {
  const trimmed = (label || "").trim();
  const m = trimmed.match(/^\(Recommended\)\s*(.*)$/i);
  if (m) {
    return { text: m[1].trim() || trimmed, recommended: true };
  }
  return { text: trimmed, recommended: false };
}

/**
 * Centered iOS Liquid Glass interactive multi-choice modal for Antigravity `ask_question`
 * and Codex `item/tool/requestUserInput`. Stays cleanly inside visualViewport above the keyboard.
 */
export function QuestionModal({ questions, onSubmit }: QuestionModalProps) {
  const { t } = useI18n();
  const current = questions[0] || null;
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [selected, setSelected] = useState<Record<string, string[]>>({});
  const [otherText, setOtherText] = useState<Record<string, string>>({});
  const [submittingId, setSubmittingId] = useState("");

  useEffect(() => {
    if (!current) return;
    setNowSec(Math.floor(Date.now() / 1000));
    const initSel: Record<string, string[]> = {};
    for (const q of current.questions) {
      // Pre-select recommended option for single-select questions when explicitly marked
      if (!q.is_multi_select && q.options.length > 0) {
        const rec = q.options.find((o) => /^\(Recommended\)/i.test(o.label.trim()));
        if (rec) {
          initSel[q.id] = [rec.label];
        }
      }
    }
    setSelected(initSel);
    setOtherText({});
    const tmr = window.setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => window.clearInterval(tmr);
  }, [current?.id]);

  function toggleOption(qId: string, optLabel: string, isMulti: boolean) {
    setSelected((prev) => {
      const cur = prev[qId] || [];
      if (isMulti) {
        const exists = cur.includes(optLabel);
        return {
          ...prev,
          [qId]: exists ? cur.filter((x) => x !== optLabel) : [...cur, optLabel],
        };
      }
      return { ...prev, [qId]: [optLabel] };
    });
  }

  const allAnswered = Boolean(
    current &&
      current.questions.every((q) => {
        const picks = selected[q.id] || [];
        if (picks.length === 0) return false;
        if (picks.includes(OTHER_SENTINEL)) {
          const custom = (otherText[q.id] || "").trim();
          const nonOther = picks.filter((x) => x !== OTHER_SENTINEL);
          return Boolean(custom) || nonOther.length > 0;
        }
        return true;
      })
  );

  async function handleSend(cancelled: boolean) {
    if (!current || submittingId) return;
    setSubmittingId(current.id);
    try {
      const finalAnswers: Record<string, string[]> = {};
      if (!cancelled) {
        for (const q of current.questions) {
          const picks = selected[q.id] || [];
          const resolved: string[] = [];
          for (const p of picks) {
            if (p === OTHER_SENTINEL) {
              const custom = (otherText[q.id] || "").trim();
              if (custom) resolved.push(custom);
            } else {
              resolved.push(p);
            }
          }
          if (resolved.length > 0) {
            finalAnswers[q.id] = resolved;
          }
        }
      }
      await onSubmit(current.id, finalAnswers, cancelled);
    } finally {
      setSubmittingId("");
    }
  }

  const remain = current ? Math.max(0, current.expires_at - nowSec) : 0;
  const busy = Boolean(current && submittingId === current.id);
  const isCodex = current?.engine === "codex";

  return (
    <AnimatePresence>
      {current && (
        <motion.div
          key="question-modal-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          style={{ top: "var(--vv-top, 0px)", height: "var(--vvh, 100dvh)" }}
          className="fixed left-0 right-0 z-[82] bg-[#0F172A]/34 backdrop-blur-[5px]"
        />
      )}
      {current && (
        <motion.div
          key={`question-modal-card-${current.id}`}
          initial={{ opacity: 0, scale: 0.94, y: 14 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={{ opacity: 0, scale: 0.95, y: 10 }}
          transition={{ type: "spring", stiffness: 400, damping: 32 }}
          style={{ top: "var(--vv-top, 0px)", height: "var(--vvh, 100dvh)" }}
          className="fixed left-0 right-0 z-[83] flex items-center justify-center px-3.5 py-4 pointer-events-none"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={t("question.title")}
            className="pointer-events-auto w-full max-w-[410px] max-h-[86%] flex flex-col rounded-[28px] lg-sheet border border-[#0071E3]/22 shadow-[0_24px_64px_rgba(15,23,42,0.28)] overflow-hidden"
          >
            {/* Header */}
            <div className="shrink-0 px-4 pt-4 pb-3 border-b border-[#0F172A]/8 flex items-center justify-between gap-2">
              <div className="min-w-0 flex items-center gap-2">
                <CircleHelp className="w-4.5 h-4.5 text-[#0071E3] shrink-0" />
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="text-[15px] font-semibold text-[#1D1D1F] truncate">
                      {t("question.title")}
                    </span>
                    {isCodex && (
                      <span className="shrink-0 text-[10px] font-semibold px-1.5 py-[1px] rounded-full bg-[#1D1D1F] text-white">
                        Codex
                      </span>
                    )}
                  </div>
                  {(current.project_name || current.conversation_title) && (
                    <div className="text-[11.5px] text-[#636366] truncate">
                      {current.project_name
                        ? `${current.project_name} · ${current.conversation_title}`
                        : current.conversation_title}
                    </div>
                  )}
                </div>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                {questions.length > 1 && (
                  <span className="text-[11px] font-semibold tabular-nums px-2 py-0.5 rounded-full bg-[#F2F5FA] text-[#515154]">
                    1 / {questions.length}
                  </span>
                )}
                <span className="text-[12px] font-semibold tabular-nums px-2.5 py-0.5 rounded-full bg-[#E8F2FD] text-[#0058B3]">
                  {t("approval.seconds", { sec: remain })}
                </span>
              </div>
            </div>

            {/* Scrollable Question List */}
            <div className="flex-1 overflow-y-auto overscroll-contain px-4 py-3.5 space-y-4">
              {current.questions.map((q, qIdx) => {
                const picks = selected[q.id] || [];
                const isMulti = Boolean(q.is_multi_select);
                const otherPicked = picks.includes(OTHER_SENTINEL);
                return (
                  <div
                    key={q.id}
                    className="rounded-[20px] bg-white/88 border border-[#0F172A]/8 p-3.5 space-y-2.5"
                  >
                    <div className="flex items-start gap-2">
                      <span className="shrink-0 mt-0.5 inline-flex items-center justify-center min-w-[22px] h-[22px] px-1.5 rounded-full bg-[#E8F2FD] text-[#0058B3] text-[11px] font-bold tabular-nums">
                        Q{qIdx + 1}
                      </span>
                      <div className="min-w-0 flex-1">
                        {q.header && (
                          <div className="text-[11px] font-semibold text-[#636366] mb-0.5">
                            {q.header}
                          </div>
                        )}
                        <div className="text-[14px] font-semibold text-[#1D1D1F] leading-snug">
                          {q.question}
                        </div>
                        {isMulti && (
                          <div className="text-[11px] text-[#0058B3] font-medium mt-0.5">
                            {t("question.multi_hint")}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      {q.options.map((opt) => {
                        const isPicked = picks.includes(opt.label);
                        const { text, recommended } = splitRecommendedPrefix(opt.label);
                        return (
                          <button
                            key={opt.label}
                            type="button"
                            onClick={() => toggleOption(q.id, opt.label, isMulti)}
                            className={`w-full min-h-[44px] px-3 py-2.5 rounded-2xl border text-left flex items-start gap-2.5 transition-[background-color,border-color,transform] active:scale-[0.99] cursor-pointer touch-manipulation ${
                              isPicked
                                ? "bg-[#E8F2FD]/85 border-[#0071E3] shadow-[0_2px_8px_rgba(0,113,227,0.12)]"
                                : "bg-[#F7F9FC]/90 border-[#0F172A]/8 hover:bg-[#F2F5FA]"
                            }`}
                          >
                            <span
                              className={`mt-0.5 w-5 h-5 shrink-0 flex items-center justify-center border transition-colors ${
                                isMulti ? "rounded-[6px]" : "rounded-full"
                              } ${
                                isPicked
                                  ? "bg-[#0071E3] border-[#0071E3] text-white"
                                  : "bg-white border-[#0F172A]/22"
                              }`}
                            >
                              {isPicked && <Check className="w-3 h-3 stroke-[2.8]" />}
                            </span>
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                {recommended && (
                                  <span className="inline-flex items-center px-1.5 py-[1px] rounded-full bg-[#E6F7EC] text-[#177A35] text-[10.5px] font-semibold">
                                    {t("question.recommended")}
                                  </span>
                                )}
                                <span
                                  className={`text-[13.5px] leading-snug ${
                                    isPicked ? "font-semibold text-[#0058B3]" : "font-medium text-[#1D1D1F]"
                                  }`}
                                >
                                  {text}
                                </span>
                              </div>
                              {opt.description && (
                                <div className="mt-0.5 text-[11.5px] text-[#636366] leading-snug">
                                  {opt.description}
                                </div>
                              )}
                            </div>
                          </button>
                        );
                      })}

                      {q.allow_other !== false && (
                        <div className="space-y-1.5">
                          <button
                            type="button"
                            onClick={() => toggleOption(q.id, OTHER_SENTINEL, isMulti)}
                            className={`w-full min-h-[42px] px-3 py-2 rounded-2xl border text-left flex items-center gap-2.5 transition-colors cursor-pointer touch-manipulation ${
                              otherPicked
                                ? "bg-[#E8F2FD]/85 border-[#0071E3]"
                                : "bg-[#F7F9FC]/70 border-dashed border-[#0F172A]/16"
                            }`}
                          >
                            <span
                              className={`w-5 h-5 shrink-0 flex items-center justify-center border ${
                                isMulti ? "rounded-[6px]" : "rounded-full"
                              } ${
                                otherPicked
                                  ? "bg-[#0071E3] border-[#0071E3] text-white"
                                  : "bg-white border-[#0F172A]/22"
                              }`}
                            >
                              {otherPicked && <Check className="w-3 h-3 stroke-[2.8]" />}
                            </span>
                            <span className="text-[13px] font-medium text-[#515154]">
                              {t("question.other_option")}
                            </span>
                          </button>
                          {otherPicked && (
                            <input
                              type="text"
                              value={otherText[q.id] || ""}
                              onChange={(e) =>
                                setOtherText((prev) => ({ ...prev, [q.id]: e.target.value }))
                              }
                              placeholder={t("question.other_placeholder")}
                              className="w-full h-11 px-3.5 rounded-2xl bg-white border border-[#0071E3]/45 text-[16px] text-[#1D1D1F] placeholder:text-[#8E8E93] focus:outline-none focus:ring-2 focus:ring-[#0071E3]/20"
                            />
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Footer Actions */}
            <div className="shrink-0 px-4 py-3 border-t border-[#0F172A]/8 bg-white/55 grid grid-cols-2 gap-2.5">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleSend(true)}
                className="h-11 rounded-full bg-[#F2F5FA] text-[#515154] text-[13.5px] font-semibold inline-flex items-center justify-center gap-1.5 active:scale-[0.97] disabled:opacity-50 cursor-pointer touch-manipulation"
              >
                <Monitor className="w-4 h-4" />
                {isCodex ? t("question.cancel") : t("question.defer_desktop")}
              </button>
              <button
                type="button"
                disabled={busy || !allAnswered}
                onClick={() => void handleSend(false)}
                className="h-11 rounded-full bg-[#0071E3] text-white text-[13.5px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.30)] inline-flex items-center justify-center gap-1.5 active:scale-[0.97] disabled:opacity-45 cursor-pointer touch-manipulation"
              >
                <Send className="w-3.5 h-3.5" />
                {busy ? t("question.submitting") : t("question.submit")}
              </button>
            </div>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
