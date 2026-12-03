import { useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion, useDragControls } from "framer-motion";
import { ChevronDown, RefreshCw, Search, Sparkles, X } from "lucide-react";
import type { SkillItem } from "../types";

interface SkillPickerSheetProps {
  open: boolean;
  skills: SkillItem[];
  loading?: boolean;
  onClose: () => void;
  onRefresh?: () => void;
  onSelect: (skill: SkillItem) => void;
}

const SCOPE_ORDER: Array<{ key: SkillItem["scope"]; title: string }> = [
  { key: "workspace", title: "当前项目专属" },
  { key: "user", title: "电脑个人技能" },
  { key: "plugin", title: "已启用插件技能" },
  { key: "builtin", title: "Antigravity 系统内置" },
];

export function SkillPickerSheet({
  open,
  skills,
  loading = false,
  onClose,
  onRefresh,
  onSelect,
}: SkillPickerSheetProps) {
  const [query, setQuery] = useState("");
  const [showBuiltin, setShowBuiltin] = useState(false);
  const [detent, setDetent] = useState<"half" | "full">("half");
  const dragControls = useDragControls();

  useEffect(() => {
    if (!open) setDetent("half");
  }, [open]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return skills;
    return skills.filter(
      (s) =>
        s.name.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.scope_label.toLowerCase().includes(q)
    );
  }, [skills, query]);

  const grouped = useMemo(() => {
    const map: Record<string, SkillItem[]> = {
      workspace: [],
      user: [],
      plugin: [],
      builtin: [],
    };
    for (const s of filtered) {
      (map[s.scope] || map.user).push(s);
    }
    return SCOPE_ORDER.map((g) => ({ ...g, items: map[g.key] || [] })).filter(
      (g) => g.items.length > 0
    );
  }, [filtered]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="skillpicker-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={onClose}
          className="fixed inset-0 z-50 bg-[#0F172A]/26 backdrop-blur-[4px] touch-manipulation"
        />
      )}
      {open && (
        <motion.div
          key="skillpicker-sheet"
          initial={{ y: "100%", height: "66vh" }}
          animate={{ y: 0, height: detent === "full" ? "92vh" : "66vh" }}
          exit={{ y: "100%" }}
          transition={{ type: "spring", stiffness: 340, damping: 32 }}
          drag="y"
          dragControls={dragControls}
          dragListener={false}
          dragConstraints={{ top: 0, bottom: 0 }}
          dragElastic={{ top: 0.22, bottom: 0.35 }}
          onDragEnd={(_, info) => {
            if (info.offset.y < -55 || info.velocity.y < -350) {
              setDetent("full");
              return;
            }
            if (detent === "full") {
              if (info.offset.y > 220 || info.velocity.y > 620) onClose();
              else if (info.offset.y > 65 || info.velocity.y > 300) setDetent("half");
            } else if (info.offset.y > 90 || info.velocity.y > 420) {
              onClose();
            }
          }}
          className="fixed inset-x-0 bottom-0 z-50 flex flex-col rounded-t-[28px] lg-sheet safe-bottom"
        >
          <div
            onPointerDown={(e) => dragControls.start(e)}
            className="shrink-0 rounded-t-[28px] border-b border-[#0F172A]/8 touch-none select-none cursor-grab active:cursor-grabbing"
          >
            <button
              type="button"
              onClick={() => setDetent((d) => (d === "full" ? "half" : "full"))}
              aria-label={detent === "full" ? "切换至半屏视图" : "展开至全屏视图"}
              className="w-full flex justify-center pt-2.5 pb-1.5 cursor-pointer"
            >
              <span className="w-10 h-1 rounded-full bg-[#1D1D1F]/22" aria-hidden="true" />
            </button>
            <div className="flex items-center justify-between px-4 pb-2.5">
              <div className="flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-[#0071E3]" />
                <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
                  调用电脑 Skill（{skills.length}）
                </h2>
              </div>
              <div
                className="flex items-center gap-1"
                onPointerDown={(e) => e.stopPropagation()}
              >
                {onRefresh && (
                  <button
                    type="button"
                    onClick={onRefresh}
                    aria-label="刷新技能列表"
                    className="w-10 h-10 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 cursor-pointer touch-manipulation"
                  >
                    <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin text-[#0071E3]" : ""}`} />
                  </button>
                )}
                <button
                  type="button"
                  onClick={onClose}
                  aria-label="关闭技能列表"
                  className="w-10 h-10 -mr-1.5 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 cursor-pointer touch-manipulation"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>

          <div className="px-4 pt-3 pb-2 shrink-0">
            <div className="relative">
              <Search className="w-4 h-4 text-[#636366] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索技能名或用途，如 laohu、游戏、视频…"
                className="w-full h-11 pl-9.5 pr-3.5 rounded-full bg-white/90 border border-[#0F172A]/10 text-[16px] text-[#1D1D1F] placeholder:text-[#636366] focus:outline-none focus:border-[#0071E3] focus:ring-2 focus:ring-[#0071E3]/15"
              />
            </div>
            <p className="mt-1.5 px-1 text-[11.5px] text-[#636366]">
              点击技能即可插入 <code className="px-1 py-0.5 rounded bg-[#E8F1FD] text-[#0052A5]">/skill-name</code> 指令；也可直接在输入框打 <code className="px-1 py-0.5 rounded bg-[#E8F1FD] text-[#0052A5]">/</code> 快速联想。
            </p>
          </div>

          <div className="flex-1 overflow-y-auto px-4 pb-4 space-y-3.5">
            {grouped.length === 0 ? (
              <div className="py-10 text-center text-[13.5px] text-[#636366]">
                {loading ? "正在扫描电脑技能目录…" : "没有匹配的技能"}
              </div>
            ) : (
              grouped.map((group) => {
                const isBuiltinCollapsed =
                  group.key === "builtin" && !query.trim() && !showBuiltin;
                return (
                  <section key={group.key} className="space-y-1.5">
                    <div className="flex items-center justify-between px-1">
                      <span className="text-[12px] font-semibold text-[#515154]">
                        {group.title}（{group.items.length}）
                      </span>
                      {group.key === "builtin" && !query.trim() && (
                        <button
                          type="button"
                          onClick={() => setShowBuiltin((v) => !v)}
                          className="inline-flex items-center gap-1 text-[12px] font-medium text-[#0071E3] py-1 px-2 rounded-full cursor-pointer touch-manipulation"
                        >
                          {showBuiltin ? "收起" : "展开查看"}
                          <ChevronDown
                            className={`w-3.5 h-3.5 transition-transform ${
                              showBuiltin ? "rotate-180" : ""
                            }`}
                          />
                        </button>
                      )}
                    </div>

                    {!isBuiltinCollapsed && (
                      <div className="bg-white/90 rounded-[20px] border border-white/95 shadow-[0_2px_14px_rgba(15,23,42,0.045)] divide-y divide-[#0F172A]/6 overflow-hidden">
                        {group.items.map((s) => (
                          <button
                            key={`${s.scope}-${s.name}`}
                            type="button"
                            onClick={() => {
                              onSelect(s);
                              setQuery("");
                              onClose();
                            }}
                            className="w-full text-left px-3.5 py-3 hover:bg-[#E8F2FD]/55 active:bg-[#E8F2FD] transition-colors cursor-pointer touch-manipulation"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-mono text-[13.5px] font-semibold text-[#0058B3] truncate">
                                {s.slash_command}
                              </span>
                              <span className="shrink-0 text-[10.5px] font-medium px-2 py-0.5 rounded-full bg-[#F2F5FA] text-[#515154]">
                                {s.scope_label}
                              </span>
                            </div>
                            {s.description && (
                              <p className="mt-1 text-[12.5px] leading-snug text-[#515154] line-clamp-2">
                                {s.description}
                              </p>
                            )}
                          </button>
                        ))}
                      </div>
                    )}
                  </section>
                );
              })
            )}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
