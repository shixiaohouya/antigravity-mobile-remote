export type AgentEngine = "antigravity" | "codex";

export interface ContextMetrics {
  model: string | null;
  context_used_tokens: number;
  context_limit_tokens: number;
  context_used_percent: number;
  cache_hit_rate: number;
  cache_read_tokens: number;
  last_input_tokens: number;
  last_output_tokens: number;
  cumulative_total_tokens: number;
  cumulative_new_tokens: number;
  model_calls: number;
  user_turns: number;
}

export interface ModifiedFile {
  path: string;
  name: string;
  edit_count: number;
  last_step: number;
  last_tool: string;
  updated_at: string;
}

export interface ConversationItem {
  id: string;
  engine?: AgentEngine;
  project_id: string;
  project_name: string;
  title: string;
  summary: string;
  run_state: "RUN_STATE_IDLE" | "RUN_STATE_RUNNING" | "RUN_STATE_CANCELLING" | string;
  model: string;
  reasoning_effort?: string;
  approval_mode?: string;
  cwd?: string;
  created_at: string;
  updated_at: string;
  step_count: number;
  context?: Partial<ContextMetrics> | null;
  context_used_percent?: number;
  modified_files?: ModifiedFile[];
  pinned: boolean;
  starred: boolean;
  archived: boolean;
  tags?: string[];
  parent_conversation_id?: string;
}

export interface ProjectItem {
  id: string;
  engine?: AgentEngine;
  name: string;
  primary_folder: string;
  folders: string[];
  conversation_count: number;
  last_active_at: string;
}

export interface ProjectConversationGroup {
  project_id: string;
  project_name: string;
  primary_folder: string;
  total_count: number;
  running_count: number;
  last_active_at: string;
  has_more: boolean;
  conversations: ConversationItem[];
}

export interface BootstrapGroup {
  project_id: string;
  project_name: string;
  primary_folder: string;
  total_count: number;
  running_count: number;
  last_active_at: string;
  has_more: boolean;
  conversation_ids: string[];
}

export interface BootstrapPayload {
  engine?: AgentEngine;
  revision: number;
  projects: ProjectItem[];
  conversations: ConversationItem[];
  recent_ids: string[];
  groups: BootstrapGroup[];
  counts: {
    conversations: number;
    projects: number;
  };
  system_status: SystemStatus;
}

export type BootstrapResult =
  | { notModified: true }
  | { notModified: false; data: BootstrapPayload };

export interface ModelItem {
  id: string;
  label: string;
  engine?: AgentEngine;
  default_effort?: string;
  supported_efforts?: string[];
  context_window?: number;
  description?: string;
}

export interface ToolCallItem {
  name: string;
  summary?: string;
  args?: Record<string, unknown>;
}

export type StepToolCall = ToolCallItem;

export interface StepAttachment {
  filename: string;
  mime_type: string;
  path: string;
  is_image: boolean;
}

export interface TranscriptStep {
  step_index: number;
  kind: "user" | "assistant" | "tool_result" | "system";
  origin?: "mobile" | "desktop";
  subtype?: string;
  status: string;
  created_at: string;
  content: string;
  media?: string[];
  attachments?: StepAttachment[];
  model?: string | null;
  thinking?: string;
  has_thinking?: boolean;
  tool_calls?: ToolCallItem[];
  usage?: {
    input_tokens: number;
    cache_read_tokens: number;
    output_tokens: number;
  };
  truncated?: boolean;
}

export interface LiveActivity {
  label: string;
  focus?: string;
  tool_name?: string;
  step_count: number;
  updated_at: string;
}

export interface ActiveSubagentItem {
  id: string;
  title: string;
  model: string;
  status_label: string;
  step_count: number;
  started_at: string;
  updated_at: string;
}

export interface StepsPayload {
  conversation_id: string;
  steps: TranscriptStep[];
  latest_step_index: number;
  total_raw_steps?: number;
  run_state: string;
  context: ContextMetrics;
  modified_files?: ModifiedFile[];
  live_activity?: LiveActivity | null;
  active_subagents?: ActiveSubagentItem[];
  has_more_before?: boolean;
  ctx_rev?: number;
  mod_files_rev?: number;
  act_rev?: number;
}

export interface StepsQueryOptions {
  beforeStep?: number;
  slim?: boolean;
  includeThinking?: boolean;
  markRead?: boolean;
}

export interface StepThinkingPayload {
  conversation_id: string;
  step_index: number;
  thinking: string;
}

export interface UploadedAttachment {
  id: string;
  filename: string;
  stored_path: string;
  mime_type: string;
  size_bytes: number;
  has_thumb: boolean;
  thumb_url: string;
  raw_url: string;
  localPreviewUrl?: string;
}

export interface CodexBridgeStatus {
  available: boolean;
  cli_available: boolean;
  codex_bin: string;
  version: string;
  db_available: boolean;
  app_server_running: boolean;
  default_model: string;
  default_effort: string;
  default_approval_policy: string;
  default_sandbox_mode: string;
  counts?: {
    conversations: number;
    projects: number;
  };
}

export interface SystemStatus {
  hostname: string;
  bonjour_url: string;
  lan_ip: string;
  lan_url: string;
  desktop_bridge: {
    ls_configured: boolean;
    ls_address: string;
    ls_reachable: boolean;
    agentapi_bin: string;
    agentapi_available: boolean;
    error: string;
  };
  codex_bridge?: CodexBridgeStatus;
  available_engines?: AgentEngine[];
  counts: {
    conversations: number;
    projects: number;
  };
}

export interface FilesDiffPayload {
  conversation_id: string;
  modified_files: ModifiedFile[];
  git: {
    is_git: boolean;
    folder?: string;
    status: { code: string; file: string }[];
    diff: string;
    diff_truncated?: boolean;
  };
}

export interface CachedThread {
  conversationId: string;
  steps: TranscriptStep[];
  latestStepIndex: number;
  runState: string;
  context: ContextMetrics | null;
  modifiedFiles: ModifiedFile[];
  draft?: string;
  scrollTop?: number;
  updatedAt: number;
}

export interface AgentNotification {
  id: string;
  engine?: AgentEngine;
  kind: "task_done" | "task_error" | string;
  conversation_id: string;
  title: string;
  project_name: string;
  snippet: string;
  termination_reason: string;
  created_at: number;
  read: boolean;
}

export interface PendingApprovalItem {
  id: string;
  engine?: AgentEngine;
  conversation_id: string;
  conversation_title: string;
  project_name: string;
  tool_name: string;
  command_preview: string;
  risk_reason: string;
  created_at: number;
  expires_at: number;
  remaining_seconds: number;
}

export interface QuestionOptionItem {
  label: string;
  description?: string;
}

export interface QuestionFieldItem {
  id: string;
  header?: string;
  question: string;
  options: QuestionOptionItem[];
  is_multi_select?: boolean;
  allow_other?: boolean;
}

export interface PendingQuestionItem {
  id: string;
  engine?: AgentEngine;
  conversation_id: string;
  conversation_title: string;
  project_name: string;
  questions: QuestionFieldItem[];
  created_at: number;
  expires_at: number;
  remaining_seconds: number;
}

export interface SkillItem {
  name: string;
  description: string;
  scope: "workspace" | "user" | "plugin" | "builtin";
  scope_label: string;
  plugin_name?: string;
  slash_command: string;
  manual_only?: boolean;
  engine?: AgentEngine;
  path?: string;
}

export interface DocumentContentPayload {
  path: string;
  name: string;
  ext: string;
  is_markdown: boolean;
  size_bytes: number;
  truncated: boolean;
  content: string;
}

export type FilePreviewKind =
  | "image"
  | "video"
  | "audio"
  | "pdf"
  | "html"
  | "text"
  | "other";

export interface FileInfoPayload {
  path: string;
  name: string;
  ext: string;
  kind: FilePreviewKind;
  mime_type: string;
  size_bytes: number;
  can_copy_text: boolean;
  pdf_render_available?: boolean;
  pdf_page_count?: number;
  video_hls_available?: boolean;
  video_recommend_smooth?: boolean;
}

export interface PreviewTicketPayload {
  ticket: string;
  kind: "html" | "raw" | "hls";
  filename: string;
  url: string;
  expires_in: number;
}

export interface VideoHlsPayload extends PreviewTicketPayload {
  kind: "hls";
  state: "transcoding" | "ready";
  ready_segments: number;
}

export interface VideoOpenPayload {
  info: FileInfoPayload;
  native_url: string;
  hls: VideoHlsPayload | null;
}

export interface PushConfigPayload {
  supported: boolean;
  vapid_public_key: string;
  subscribed: boolean;
  subscription_count: number;
}

export interface FaceIdStatusPayload {
  enabled: boolean;
  credential_count: number;
  credential_ids?: string[];
  rp_id: string;
}
