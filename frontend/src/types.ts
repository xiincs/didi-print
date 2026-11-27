export interface FilePages {
  page_count: number;
  kind: string;
}

export type ImageVerdict =
  | 'clean'
  | 'printable'
  | 'other'
  | 'unreadable'
  | 'uncertain';

export type ImageAIStatus =
  | 'queued'
  | 'reviewing'
  | 'optimizing'
  | 'ready'
  | 'rejected'
  | 'failed'
  | 'skipped';

export interface ImageSummary {
  analyzed: boolean;
  needs_attention: boolean;
  issue_count: number;
  confirm_count: number;
  page_count: number | null;
  mode: 'auto' | 'original';
  summary: string;
  revision: string;
  ai_status: ImageAIStatus;
  // 后台 Agent 当前正在做什么；处理完成后为空。
  activity: string;
  verdict: ImageVerdict | null;
  reason: string;
  warnings: string[];
  hidden: boolean;
}

export interface FileItem {
  id: string;
  name: string;
  kind: 'pdf' | 'word' | 'image' | 'other';
  pages: number | null;
  size_mb: number;
  received_at: string;
  status: string;
  thumbnail_url: string;
  group_key?: string | null;
  image?: ImageSummary | null;
}

export interface ImageIssue {
  code: string;
  severity: 'notice' | 'confirm';
  message: string;
}

export interface ImageReport {
  file_id: string;
  analyzed: boolean;
  doc_type: 'document' | 'photo';
  width: number;
  height: number;
  blur_score: number | null;
  brightness: number;
  page_count: number;
  mode: 'auto' | 'original';
  rotation: number;
  crop: boolean;
  split: boolean;
  split_available: boolean;
  corners: number[][] | null;
  detected_corners: number[][] | null;
  revision: string;
  actions: string[];
  issues: ImageIssue[];
  needs_attention: boolean;
  suggested: {
    crop: boolean;
    split: boolean;
    rotation: number;
  };
  ai_status: ImageAIStatus;
  // 后台 Agent 当前正在做什么；处理完成后为空。
  activity: string;
  verdict: ImageVerdict | null;
  reason: string;
  summary: string;
  warnings: string[];
  ai_pending: boolean;
  hidden: boolean;
}

export interface ImageAdjustmentPatch {
  mode?: 'auto' | 'original';
  rotation?: 0 | 90 | 180 | 270;
  crop?: 'auto' | 'none';
  split?: 'auto' | 'always' | 'never';
  corners?: number[][] | null;
}

export interface FileList {
  files: FileItem[];
  hidden_image_count: number;
}

export interface PendingImageReview {
  code: 'image_review_pending';
  message: string;
  count: number;
  file_ids: string[];
  names: string[];
}

export interface PrintOptions {
  paper: string;
  color: 'mono' | 'color';
  duplex: 'simplex' | 'duplex';
  copies: number;
  fit: 'fit' | 'actual';
  orientation: 'portrait' | 'landscape';
  page_range?: string | null;
  reverse_order?: boolean;
}

export type Intent =
  | 'list_files'
  | 'print'
  | 'preview'
  | 'cancel'
  | 'status'
  | 'help'
  | 'content'
  | 'confirm'
  | 'deny'
  | 'unknown';

export type AgentAction =
  | 'none'
  | 'show_files'
  | 'show_preview'
  | 'show_confirm'
  | 'submit_print'
  | 'cancel_print'
  | 'show_status'
  | 'show_help'
  | 'ask_clarify'
  | 'content_search';

export interface AgentReply {
  message: string;
  intent: Intent;
  action: AgentAction;
  file_ids: string[];
  options: PrintOptions | null;
  requires_confirmation: boolean;
  confirmation_token: string | null;
  data: Record<string, unknown>;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  created_at: string;
}

export type PrinterState =
  | 'online'
  | 'offline'
  | 'paper_out'
  | 'jammed'
  | 'toner_low'
  | 'error'
  | 'unknown';

export interface PrinterStatus {
  backend: string;
  printer_name: string;
  state: PrinterState;
  message: string;
  queue_jobs: number | null;
}

export interface PrinterCapabilities {
  backend: string;
  printer_name: string;
  online: boolean | null;
  supports_color: boolean | null;
  supports_duplex: boolean | null;
  papers: string[];
  source: string;
}

export interface PrinterInfo {
  status: PrinterStatus;
  capabilities: PrinterCapabilities;
}

export interface WechatDetection {
  available: boolean;
  roots: string[];
  account_count: number;
  notes: string[];
}

export interface SystemStatus {
  service: { version: string; started_at: string };
  printer: PrinterStatus;
  printer_capabilities: PrinterCapabilities;
  wechat: WechatDetection;
  agent: {
    llm_ready: boolean;
    api_key_present: boolean;
    model: string;
    rules_only: boolean;
  };
  pending_files: number;
  watcher_running: boolean;
  lan_only: boolean;
}

export type DocumentBlockType =
  | 'heading'
  | 'paragraph'
  | 'list'
  | 'table'
  | 'pinyin'
  | 'grid'
  | 'answer_lines'
  | 'fill_fields'
  | 'divider'
  | 'page_break';

export interface DocumentBlock {
  type: DocumentBlockType;
  text?: string;
  level?: number;
  items?: string[];
  ordered?: boolean;
  headers?: string[];
  rows?: string[][];
  lines?: string[];
  pinyin_position?: 'above' | 'below';
  grid_rows?: number;
  grid_cols?: number;
  grid_style?: 'tian' | 'blank';
  answer_lines_per_item?: number;
  answer_count?: number;
  answer_line_height_mm?: number;
  fill_columns?: number;
  style?: Record<string, unknown>;
}

export interface CustomDocument {
  title: string;
  subtitle: string;
  blocks: DocumentBlock[];
  font_size_pt: number;
  paper: 'A4' | 'A5';
  orientation: 'portrait' | 'landscape';
  design?: Record<string, unknown>;
  source_url: string;
  source_name: string;
  notes: string;
}

export interface CustomChatResult {
  reply: string;
  document: CustomDocument;
  render_id: string;
  preview_url: string;
  warnings: string[];
  wechat_text?: string | null;
  wechat_char_count?: number | null;
}

export interface WechatTextCaptureResult {
  text: string;
  char_count: number;
  document: CustomDocument;
  render_id: string;
  preview_url: string;
  warnings: string[];
}

export interface CustomPrompt {
  prompt: string;
}

export interface PoemHit {
  title: string;
  author: string;
  dynasty: string;
  lines: string[];
  source_url: string;
  source_name: string;
  variant_note: string | null;
}

export interface PoemSearchResult {
  query: string;
  hits: PoemHit[];
  notes: string;
}

export interface PoemOptions {
  pinyin_position: 'above' | 'below';
  font_size_pt: number;
  pinyin_size_pt: number;
  show_source: boolean;
  copies: number;
}

export interface ContentRender {
  render_id: string;
  title: string;
  preview_url: string;
  source_url: string;
  source_name: string;
  warnings: string[];
}

export interface PrintJob {
  id: string;
  file_ids: string[];
  backend: string;
  printer_name: string;
  status: string;
  error: string | null;
  created_at: string;
  submitted_at: string | null;
  completed_at: string | null;
}
