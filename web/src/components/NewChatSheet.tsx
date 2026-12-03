import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion, useDragControls } from "framer-motion";
import { Film, ImagePlus, Paperclip, Send, Sparkles, X } from "lucide-react";
import type {
  ConversationItem,
  ModelItem,
  ProjectItem,
  SkillItem,
  UploadedAttachment,
} from "../types";
import { api, ApiError, withAuthToken } from "../lib/api";
import { formatBytes } from "../lib/format";
import { SkillPickerSheet } from "./SkillPickerSheet";

interface NewChatSheetProps {
  open: boolean;
  onClose: () => void;
  projects: ProjectItem[];
  models: ModelItem[];
  defaultProjectId: string;
  onCreated: (
    conversation: ConversationItem,
    initialPrompt: string,
    initialAttachments: UploadedAttachment[]
  ) => void;
  onToast: (msg: string) => void;
}

export function NewChatSheet({
  open,
  onClose,
  projects,
  models,
  defaultProjectId,
  onCreated,
  onToast,
}: NewChatSheetProps) {
  const [projectId, setProjectId] = useState(defaultProjectId || projects[0]?.id || "");
  const [model, setModel] = useState("");
  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [attachments, setAttachments] = useState<UploadedAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [skillPickerOpen, setSkillPickerOpen] = useState(false);
  const [detent, setDetent] = useState<"half" | "full">("half");
  const photoInputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const promptRef = useRef<HTMLTextAreaElement>(null);
  const dragControls = useDragControls();

  useEffect(() => {
    if (open) {
      setProjectId(defaultProjectId || projects[0]?.id || "");
    } else {
      setDetent("half");
    }
  }, [open, defaultProjectId, projects]);

  const loadSkills = useCallback(
    async (refresh = false) => {
      setSkillsLoading(true);
      try {
        const res = await api.listSkills({
          project_id: projectId || undefined,
          refresh,
        });
        setSkills(res.skills || []);
      } catch {
        // non-blocking
      } finally {
        setSkillsLoading(false);
      }
    },
    [projectId]
  );

  const slashQuery = useMemo(() => {
    const m = prompt.match(/(?:^|\s)\/([a-zA-Z0-9_-]*)$/);
    return m ? m[1].toLowerCase() : null;
  }, [prompt]);

  useEffect(() => {
    if (open && (skillPickerOpen || slashQuery !== null) && skills.length === 0) {
      void loadSkills(false);
    }
  }, [open, skillPickerOpen, slashQuery, skills.length, loadSkills]);

  const slashSuggestions = useMemo(() => {
    if (slashQuery === null || skills.length === 0) return [];
    return skills
      .filter(
        (s) =>
          !slashQuery ||
          s.name.toLowerCase().includes(slashQuery) ||
          s.description.toLowerCase().includes(slashQuery)
      )
      .slice(0, 60);
  }, [slashQuery, skills]);

  function insertSkillCommand(skill: SkillItem) {
    const cmd = `${skill.slash_command} `;
    setPrompt((prev) => {
      if (/(?:^|\s)\/[a-zA-Z0-9_-]*$/.test(prev)) {
        return prev.replace(/(^|\s)\/[a-zA-Z0-9_-]*$/, `$1${cmd}`);
      }
      if (!prev.trim()) return cmd;
      return prev.endsWith(" ") || prev.endsWith("\n") ? `${prev}${cmd}` : `${prev} ${cmd}`;
    });
    window.setTimeout(() => promptRef.current?.focus(), 40);
  }

  async function handleFileSelect(files: FileList | File[] | null) {
    if (!files || files.length === 0) return;
    setUploading(true);
    try {
      const uploaded = await api.uploadFiles(Array.from(files), {
        project_id: projectId || undefined,
      });
      setAttachments((prev) => [...prev, ...uploaded]);
      onToast(`已上传 ${uploaded.length} 个附件`);
    } catch (err: unknown) {
      onToast(err instanceof ApiError ? err.message : "上传失败");
    } finally {
      setUploading(false);
      if (photoInputRef.current) photoInputRef.current.value = "";
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  function handleTextareaPaste(e: React.ClipboardEvent<HTMLTextAreaElement>) {
    const items = e.clipboardData?.items;
    if (!items) return;
    const files: File[] = [];
    for (const item of Array.from(items)) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f) files.push(f);
      }
    }
    if (files.length > 0) {
      e.preventDefault();
      onToast("检测到粘贴图片，正在上传…");
      handleFileSelect(files);
    }
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!prompt.trim() && attachments.length === 0) {
      onToast("请输入任务内容或添加截图/文件");
      return;
    }
    setSubmitting(true);
    const submittedPrompt = prompt.trim();
    const submittedAttachments = [...attachments];
    try {
      const res = await api.createConversation({
        project_id: projectId || undefined,
        title: title.trim() || undefined,
        model: model || undefined,
        prompt: submittedPrompt,
        attachment_ids: submittedAttachments.map((a) => a.id),
      });
      setPrompt("");
      setTitle("");
      setAttachments([]);
      onClose();
      onCreated(res.conversation, submittedPrompt, submittedAttachments);
    } catch (err: unknown) {
      onToast(err instanceof ApiError ? err.message : "创建桌面会话失败");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <>
      <AnimatePresence>
        {open && (
        <motion.div
          key="newchat-bg"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={onClose}
          className="fixed inset-0 z-40 bg-[#0F172A]/24 backdrop-blur-[3px] touch-manipulation"
        />
      )}
      {open && (
        <motion.div
          key="newchat-sheet"
          initial={{ y: "100%" }}
          animate={{ y: 0, maxHeight: detent === "full" ? "93vh" : "76vh" }}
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
            className="rounded-t-[28px] border-b border-[#0F172A]/6 touch-none select-none cursor-grab active:cursor-grabbing"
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
              <h2 className="text-[16.5px] font-semibold tracking-tight text-[#1D1D1F]">
                新建桌面端任务
              </h2>
              <button
                type="button"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={onClose}
                aria-label="关闭新建任务"
                className="w-11 h-11 -mr-2 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 cursor-pointer touch-manipulation"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          <form onSubmit={handleCreate} className="overflow-y-auto p-4 space-y-3.5">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[12.5px] font-medium text-[#515154] mb-1">
                  目标项目（与电脑桌面端同步）
                </label>
                <select
                  value={projectId}
                  onChange={(e) => setProjectId(e.target.value)}
                  className="w-full h-11 px-3 rounded-2xl bg-white/88 border border-[#0F172A]/10 text-[16px] text-[#1D1D1F] focus:outline-none focus:border-[#0071E3] focus:ring-2 focus:ring-[#0071E3]/15"
                >
                  <option value="">默认不指定项目</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-[12.5px] font-medium text-[#515154] mb-1">
                  模型选择
                </label>
                <select
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  className="w-full h-11 px-3 rounded-2xl bg-white/88 border border-[#0F172A]/10 text-[16px] text-[#1D1D1F] focus:outline-none focus:border-[#0071E3] focus:ring-2 focus:ring-[#0071E3]/15"
                >
                  <option value="">跟随桌面默认模型</option>
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <label className="block text-[12.5px] font-medium text-[#515154] mb-1">
                任务标题（选填，留空自动生成）
              </label>
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="例如：检查第 3 章参考文献格式"
                className="w-full h-11 px-3.5 rounded-2xl bg-white/88 border border-[#0F172A]/10 text-[16px] text-[#1D1D1F] placeholder:text-[#636366] focus:outline-none focus:border-[#0071E3] focus:ring-2 focus:ring-[#0071E3]/15"
              />
            </div>

            <div>
              <label className="block text-[12.5px] font-medium text-[#515154] mb-1">
                指令内容
              </label>
              <textarea
                ref={promptRef}
                rows={4}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                onPaste={handleTextareaPaste}
                placeholder="输入指令（打 / 可联想电脑 Skill），或点下方相册/文件/技能…"
                className="w-full p-3.5 rounded-2xl bg-white/88 border border-[#0F172A]/10 text-[16px] leading-relaxed text-[#1D1D1F] placeholder:text-[#636366] focus:outline-none focus:border-[#0071E3] focus:ring-2 focus:ring-[#0071E3]/15 resize-none"
              />
              {slashQuery !== null && (slashSuggestions.length > 0 || skillsLoading) && (
                <div className="mt-1.5 rounded-2xl bg-white/96 border border-[#0F172A]/8 shadow-[0_6px_20px_rgba(15,23,42,0.08)] overflow-hidden">
                  <div className="flex items-center justify-between px-3 py-1.5 bg-[#F2F5FA]/80 border-b border-[#0F172A]/6 text-[11px] font-medium text-[#636366]">
                    <span>
                      {skillsLoading
                        ? "正在加载电脑技能…"
                        : `电脑技能（${slashSuggestions.length} · 上下滑动选择）`}
                    </span>
                    <button
                      type="button"
                      onClick={() => setSkillPickerOpen(true)}
                      className="text-[#0058B3] font-semibold cursor-pointer touch-manipulation"
                    >
                      分类展开
                    </button>
                  </div>
                  {slashSuggestions.length > 0 && (
                    <div className="max-h-[200px] overflow-y-auto overscroll-contain touch-pan-y divide-y divide-[#0F172A]/6">
                      {slashSuggestions.map((sk) => (
                        <button
                          key={`${sk.scope}-${sk.name}`}
                          type="button"
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => insertSkillCommand(sk)}
                          className="w-full text-left px-3 py-2.5 hover:bg-[#E8F2FD]/60 active:bg-[#E8F2FD] flex items-center justify-between gap-2 cursor-pointer touch-manipulation"
                        >
                          <div className="min-w-0">
                            <div className="font-mono text-[12.5px] font-semibold text-[#0058B3] truncate">
                              {sk.slash_command}
                            </div>
                            {sk.description && (
                              <div className="text-[11px] text-[#636366] truncate">
                                {sk.description}
                              </div>
                            )}
                          </div>
                          <span className="shrink-0 text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#F2F5FA] text-[#515154]">
                            {sk.scope_label}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            {attachments.length > 0 && (
              <div className="flex gap-2 overflow-x-auto pb-1 no-scrollbar">
                {attachments.map((att) => (
                  <div
                    key={att.id}
                    className="relative shrink-0 flex items-center gap-2 bg-white/90 border border-[#0F172A]/8 rounded-2xl p-1.5 pr-7"
                  >
                    {att.has_thumb ? (
                      <div className="relative w-10 h-10 shrink-0">
                        <img
                          src={withAuthToken(att.thumb_url)}
                          alt={att.filename}
                          className="w-10 h-10 rounded-xl object-cover"
                        />
                        {att.mime_type.startsWith("video/") && (
                          <span className="absolute inset-0 rounded-xl bg-black/28 flex items-center justify-center text-white">
                            <Film className="w-3.5 h-3.5" />
                          </span>
                        )}
                      </div>
                    ) : (
                      <div className="w-10 h-10 rounded-xl bg-[#F2F5FA] flex items-center justify-center text-[#0071E3]">
                        {att.mime_type.startsWith("video/") ? (
                          <Film className="w-4 h-4" />
                        ) : (
                          <Paperclip className="w-4 h-4 text-[#515154]" />
                        )}
                      </div>
                    )}
                    <div className="max-w-[120px]">
                      <div className="text-[12px] font-medium text-[#1D1D1F] truncate">
                        {att.filename}
                      </div>
                      <div className="text-[11px] text-[#636366] tabular-nums">
                        {formatBytes(att.size_bytes)}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        setAttachments((prev) => prev.filter((x) => x.id !== att.id))
                      }
                      aria-label="移除附件"
                      className="absolute right-1.5 top-1.5 w-5 h-5 rounded-full bg-[#F2F5FA] text-[#515154] flex items-center justify-center cursor-pointer"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div className="flex items-center justify-between gap-1.5 pt-1">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={uploading}
                  onClick={() => photoInputRef.current?.click()}
                  aria-label="从相册选择图片或视频"
                  className="inline-flex items-center gap-1 h-11 px-3 rounded-full bg-white/88 border border-[#0F172A]/8 text-[13px] font-medium text-[#1D1D1F] active:scale-[0.97] cursor-pointer touch-manipulation shadow-xs"
                >
                  <ImagePlus className="w-4 h-4 text-[#0071E3]" />
                  {uploading ? "上传中…" : "相册"}
                </button>
                <button
                  type="button"
                  disabled={uploading}
                  onClick={() => fileInputRef.current?.click()}
                  aria-label="选择本地文件"
                  className="inline-flex items-center gap-1 h-11 px-3 rounded-full bg-white/88 border border-[#0F172A]/8 text-[13px] font-medium text-[#1D1D1F] active:scale-[0.97] cursor-pointer touch-manipulation shadow-xs"
                >
                  <Paperclip className="w-3.5 h-3.5 text-[#515154]" />
                  文件
                </button>
                <button
                  type="button"
                  onClick={() => setSkillPickerOpen(true)}
                  aria-label="调用电脑 Skill"
                  className="inline-flex items-center gap-1 h-11 px-3 rounded-full bg-white/88 border border-[#0F172A]/8 text-[13px] font-medium text-[#1D1D1F] active:scale-[0.97] cursor-pointer touch-manipulation shadow-xs"
                >
                  <Sparkles className="w-3.5 h-3.5 text-[#0071E3]" />
                  技能
                </button>
                <input
                  ref={photoInputRef}
                  type="file"
                  multiple
                  accept="image/*,video/*"
                  className="hidden"
                  onChange={(e) => handleFileSelect(e.target.files)}
                />
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.md,.csv,.json,.yaml,.yml,.xml,.html,.py,.js,.ts,.tsx,.zip,.tar,.gz,.mp3,.wav,.m4a,.mp4,.mov,.m4v,.webm,.mkv"
                  className="hidden"
                  onChange={(e) => handleFileSelect(e.target.files)}
                />
              </div>

              <button
                type="submit"
                disabled={submitting || uploading || (!prompt.trim() && attachments.length === 0)}
                className="inline-flex items-center gap-1.5 h-11 px-4 rounded-full bg-[#0071E3] hover:bg-[#0058B3] disabled:opacity-45 text-white text-[13.5px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.28)] active:scale-[0.98] cursor-pointer touch-manipulation shrink-0"
              >
                <Send className="w-4 h-4" />
                {submitting ? "发起中…" : "发给电脑"}
              </button>
            </div>
          </form>
        </motion.div>
      )}
      </AnimatePresence>
      <SkillPickerSheet
        open={skillPickerOpen}
        skills={skills}
        loading={skillsLoading}
        onClose={() => setSkillPickerOpen(false)}
        onRefresh={() => void loadSkills(true)}
        onSelect={insertSkillCommand}
      />
    </>
  );
}
