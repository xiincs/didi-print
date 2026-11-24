export interface FileItem {
  id: string;
  name: string;
  kind: 'pdf' | 'word' | 'image' | 'other';
  pages: number | null;
  size_mb: number;
  received_at: string;
  status: string;
  thumbnail_url: string;
}

export interface PrintOptions {
  paper: string;
  color: 'mono' | 'color';
  duplex: 'simplex' | 'duplex';
  copies: number;
  fit: 'fit' | 'actual';
  page_range?: string | null;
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

export interface SystemStatus {
  service: { version: string; started_at: string };
  printer: PrinterStatus;
  printer_capabilities: PrinterCapabilities;
  wechat: {
    available: boolean;
    roots: string[];
    account_count: number;
    notes: string[];
  };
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
