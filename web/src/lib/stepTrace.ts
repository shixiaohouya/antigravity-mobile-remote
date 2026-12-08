/** Pure helpers for filtering internal bookkeeping tool calls, grouping actions, and previewing folded progress notes. */

export interface RawToolCallItem {
  name: string;
  summary: string;
}

export interface ToolCategorySpec {
  key: string;
  labelZh: string;
  labelEn: string;
}

export interface ToolGroupSummary extends ToolCategorySpec {
  count: number;
}

/** Internal status / board-polling / scheduler bookkeeping tools that add noise rather than substantive steps. */
export const NOISE_TOOL_NAMES: ReadonlySet<string> = new Set([
  "update_focus",
  "update_steps",
  "read_board",
  "swarm_wait",
  "manage_task",
  "list_plugin_accounts",
]);

export function isNoiseTool(name: string): boolean {
  const norm = (name || "").trim().toLowerCase();
  if (!norm) return false;
  return NOISE_TOOL_NAMES.has(norm);
}

const TOOL_CATEGORY_MAP: Record<string, ToolCategorySpec> = {
  run_command: { key: "cmd", labelZh: "执行命令", labelEn: "Run command" },
  command_status: { key: "cmd", labelZh: "执行命令", labelEn: "Run command" },
  send_command_input: { key: "cmd", labelZh: "执行命令", labelEn: "Run command" },

  read_file: { key: "read", labelZh: "读取文件", labelEn: "Read file" },
  view_file: { key: "read", labelZh: "读取文件", labelEn: "Read file" },
  view_file_outline: { key: "read", labelZh: "读取文件", labelEn: "Read file" },
  view_code_item: { key: "read", labelZh: "读取文件", labelEn: "Read file" },
  read_resource: { key: "read", labelZh: "读取文件", labelEn: "Read file" },

  edit_file: { key: "edit", labelZh: "修改文件", labelEn: "Edit file" },
  replace_file_content: { key: "edit", labelZh: "修改文件", labelEn: "Edit file" },
  multi_replace_file_content: { key: "edit", labelZh: "修改文件", labelEn: "Edit file" },

  write_file: { key: "write", labelZh: "写入文件", labelEn: "Write file" },
  write_to_file: { key: "write", labelZh: "写入文件", labelEn: "Write file" },

  search_web: { key: "web", labelZh: "联网搜索", labelEn: "Web search" },
  read_url_content: { key: "web", labelZh: "联网搜索", labelEn: "Web search" },

  grep_search: { key: "search", labelZh: "检索文件", labelEn: "Search files" },
  find_by_name: { key: "search", labelZh: "检索文件", labelEn: "Search files" },
  list_dir: { key: "search", labelZh: "检索文件", labelEn: "Search files" },
  list_resources: { key: "search", labelZh: "检索文件", labelEn: "Search files" },

  invoke_subagent: { key: "agent", labelZh: "协作调度", labelEn: "Subagents" },
  define_subagent: { key: "agent", labelZh: "协作调度", labelEn: "Subagents" },
  send_message: { key: "agent", labelZh: "协作调度", labelEn: "Subagents" },
  manage_subagents: { key: "agent", labelZh: "协作调度", labelEn: "Subagents" },
  swarm: { key: "agent", labelZh: "协作调度", labelEn: "Subagents" },
  post_message: { key: "agent", labelZh: "协作调度", labelEn: "Subagents" },
  run_workflow: { key: "agent", labelZh: "协作调度", labelEn: "Subagents" },

  call_mcp_tool: { key: "ext", labelZh: "外部工具", labelEn: "External tool" },
  schedule: { key: "schedule", labelZh: "定时任务", labelEn: "Schedule" },
  search_marketplace: { key: "market", labelZh: "插件检索", labelEn: "Marketplace" },
  ask_question: { key: "ask", labelZh: "向你确认", labelEn: "Ask user" },
};

export function classifyTool(name: string): ToolCategorySpec {
  const raw = (name || "").trim();
  const norm = raw.toLowerCase();
  const mapped = TOOL_CATEGORY_MAP[norm];
  if (mapped) return mapped;
  if (norm.startsWith("browser")) {
    return { key: "browser", labelZh: "浏览器操作", labelEn: "Browser" };
  }
  const fallback = raw || "tool";
  return { key: `raw:${norm || "tool"}`, labelZh: fallback, labelEn: fallback };
}

/** Group tool calls by human-readable category, sorted by count descending then first-seen order. */
export function groupToolCalls(toolCalls: readonly RawToolCallItem[]): ToolGroupSummary[] {
  if (toolCalls.length === 0) return [];
  const map = new Map<string, { spec: ToolCategorySpec; count: number; order: number }>();
  let order = 0;
  for (const tc of toolCalls) {
    const spec = classifyTool(tc.name);
    const existing = map.get(spec.key);
    if (existing) {
      existing.count += 1;
    } else {
      map.set(spec.key, { spec, count: 1, order });
      order += 1;
    }
  }
  return Array.from(map.values())
    .sort((a, b) => (b.count !== a.count ? b.count - a.count : a.order - b.order))
    .map((entry) => ({
      ...entry.spec,
      count: entry.count,
    }));
}

/** Replace raw snake_case tool prefix (`run_command · ...`) with concise localized label. */
export function formatToolDetail(tc: RawToolCallItem, lang: "zh" | "en"): string {
  const spec = classifyTool(tc.name);
  const label = lang === "zh" ? spec.labelZh : spec.labelEn;
  const summary = (tc.summary || "").trim();
  if (!summary || summary === tc.name) return label;
  const sepIdx = summary.indexOf(" · ");
  if (sepIdx > 0) {
    const prefix = summary.slice(0, sepIdx).trim();
    const rest = summary.slice(sepIdx + 3).trim();
    if (prefix.toLowerCase() === (tc.name || "").trim().toLowerCase() && rest) {
      return `${label} · ${rest}`;
    }
  }
  return summary;
}

/** Produce a compact single-paragraph plain-text preview for collapsed intermediate progress notes. */
export function formatProgressPreview(rawMarkdown: string, maxChars = 140): string {
  const cleaned = rawMarkdown
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\[([^\]]+)\]\((?:file:\/\/|https?:\/\/)[^)]+\)/g, "$1")
    .replace(/^\s*#{1,6}\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
  if (cleaned.length <= maxChars) return cleaned;
  return `${cleaned.slice(0, maxChars - 1).trimEnd()}…`;
}
