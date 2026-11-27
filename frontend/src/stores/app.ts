import { defineStore } from 'pinia';
import { api, ApiError } from '../api/client';
import type {
  AgentReply,
  ChatMessage,
  FileItem,
  PrintJob,
  PrintOptions,
  PrinterInfo,
  SystemStatus,
  WechatSessions,
} from '../types';

let socket: WebSocket | null = null;
let reconnectTimer: number | null = null;
let fileRefreshTimer: number | null = null;

function localId(): string {
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function printResultText(job: PrintJob): string {
  if (job.status === 'failed') {
    return job.error || '打印没有成功，请检查打印机后重试。';
  }
  return '';
}

export const useAppStore = defineStore('app', {
  state: () => ({
    files: [] as FileItem[],
    selectedId: '',
    printer: null as PrinterInfo | null,
    system: null as SystemStatus | null,
    messages: [] as ChatMessage[],
    jobs: [] as PrintJob[],
    lastReply: null as AgentReply | null,
    wechatSessions: null as WechatSessions | null,
    showAllImages: false,
    loading: false,
    filesLoading: false,
    jobsLoading: false,
    initialized: false,
    connected: false,
    wechatProgress: '',
    error: '',
    sessionId: localStorage.getItem('didi.session') || 'pc-default',
  }),

  getters: {
    selectedFile(state): FileItem | undefined {
      return state.files.find((file) => file.id === state.selectedId) ?? state.files[0];
    },
    pendingFiles(state): FileItem[] {
      return state.files.filter((file) => file.status !== 'deleted' && file.status !== 'failed');
    },
    lastAssistantMessage(state): ChatMessage | undefined {
      return [...state.messages].reverse().find((message) => message.role === 'assistant');
    },
    acceptedSessions(state): string[] {
      return state.wechatSessions?.accepted ?? [];
    },
    hiddenImageCount(state): number {
      if (!(state.wechatSessions?.accepted.length) || state.showAllImages) {
        return 0;
      }
      return state.wechatSessions?.hidden_count ?? 0;
    },
  },

  actions: {
    async initialize(): Promise<void> {
      if (this.initialized) {
        return;
      }
      this.initialized = true;
      await Promise.allSettled([
        this.loadFiles(),
        this.loadWechatSessions(),
        this.refreshStatus(),
        this.loadHistory(),
      ]);
      this.connectEvents();
    },

    async loadFiles(): Promise<void> {
      this.filesLoading = true;
      try {
        const files = await api.listFiles(50, this.showAllImages);
        this.files = files;
        if (!this.selectedId || !files.some((file) => file.id === this.selectedId)) {
          this.selectedId = files[0]?.id ?? '';
        }
      } catch (error) {
        this.error = error instanceof Error ? error.message : String(error);
      } finally {
        this.filesLoading = false;
      }
    },

    async loadWechatSessions(): Promise<void> {
      try {
        this.wechatSessions = await api.wechatSessions();
      } catch (error) {
        this.error = error instanceof Error ? error.message : String(error);
      }
    },

    async setAcceptedSessions(keys: string[]): Promise<void> {
      this.wechatSessions = await api.setAcceptedSessions(keys);
      await this.loadFiles();
    },

    async setShowAllImages(value: boolean): Promise<void> {
      this.showAllImages = value;
      await this.loadFiles();
    },

    async refreshStatus(): Promise<void> {
      const [printer, system] = await Promise.allSettled([api.printers(), api.systemStatus()]);
      if (printer.status === 'fulfilled') {
        this.printer = printer.value;
      }
      if (system.status === 'fulfilled') {
        this.system = system.value;
      }
    },

    async loadHistory(): Promise<void> {
      try {
        this.messages = await api.chatHistory(this.sessionId);
        const lastAssistant = [...this.messages].reverse().find((message) => message.role === 'assistant');
        if (lastAssistant) {
          this.lastReply = {
            message: lastAssistant.content,
            intent: 'unknown',
            action: 'none',
            file_ids: [],
            options: null,
            requires_confirmation: false,
            confirmation_token: null,
            data: {},
          };
        }
      } catch {
        this.messages = [];
      }
    },

    selectFile(fileId: string): void {
      this.selectedId = fileId;
    },

    async sendMessage(raw: string): Promise<AgentReply | null> {
      const message = raw.trim();
      if (!message) {
        return null;
      }
      this.messages.push({
        id: localId(),
        role: 'user',
        content: message,
        created_at: new Date().toISOString(),
      });
      this.loading = true;
      this.error = '';
      try {
        const reply = await api.chat(message, this.sessionId);
        this.lastReply = reply;
        this.messages.push({
          id: localId(),
          role: 'assistant',
          content: reply.message,
          created_at: new Date().toISOString(),
        });
        if (reply.action === 'show_files') {
          await this.loadFiles();
        }
        if (reply.action === 'submit_print' && reply.confirmation_token && reply.options) {
          await this.submitReply(reply);
        }
        return reply;
      } catch (error) {
        const text = error instanceof Error ? error.message : String(error);
        this.error = text;
        this.messages.push({
          id: localId(),
          role: 'assistant',
          content: text,
          created_at: new Date().toISOString(),
        });
        return null;
      } finally {
        this.loading = false;
      }
    },

    async requestPrint(): Promise<void> {
      await this.sendMessage('打印');
    },

    async confirmPrint(): Promise<void> {
      const reply = this.lastReply;
      if (!reply?.confirmation_token || !reply.options) {
        await this.sendMessage('确认');
        return;
      }
      await this.submitReply(reply);
    },

    async submitReply(reply: AgentReply): Promise<void> {
      const token = reply.confirmation_token;
      const options = reply.options;
      if (!token || !options) {
        return;
      }
      this.loading = true;
      this.error = '';
      try {
        const job = await api.submitPrint({
          session_id: this.sessionId,
          file_ids: reply.file_ids,
          options,
          confirmation_token: token,
          idempotency_key: token,
        });
        const content = printResultText(job);
        if (content) {
          this.error = content;
          this.messages.push({
            id: localId(),
            role: 'assistant',
            content,
            created_at: new Date().toISOString(),
          });
        }
        this.lastReply = null;
        await Promise.allSettled([this.loadFiles(), this.refreshStatus(), this.loadJobs()]);
      } catch (error) {
        const text = error instanceof Error ? error.message : String(error);
        this.error = text;
        this.messages.push({
          id: localId(),
          role: 'assistant',
          content: text,
          created_at: new Date().toISOString(),
        });
      } finally {
        this.loading = false;
      }
    },

    async printFiles(
      fileIds: string[],
      options: PrintOptions,
    ): Promise<string | null> {
      const ids = fileIds.filter(Boolean);
      if (!ids.length) {
        this.error = '请先选择一个文件。';
        return this.error;
      }
      this.loading = true;
      this.error = '';
      try {
        const key = `direct-${Date.now()}-${Math.random().toString(16).slice(2)}`;
        const job = await api.printDirect(ids, options, key);
        const content = printResultText(job);
        if (content) {
          this.error = content;
        }
        await Promise.allSettled([
          this.loadFiles(),
          this.refreshStatus(),
          this.loadJobs(),
        ]);
        return content || null;
      } catch (error) {
        this.error = error instanceof Error ? error.message : String(error);
        return this.error;
      } finally {
        this.loading = false;
      }
    },

    async cancelPrint(): Promise<void> {
      this.lastReply = null;
      await this.sendMessage('取消');
    },

    async loadJobs(): Promise<void> {
      this.jobsLoading = true;
      try {
        this.jobs = await api.printJobs();
      } catch (error) {
        this.error = error instanceof Error ? error.message : String(error);
      } finally {
        this.jobsLoading = false;
      }
    },

    connectEvents(): void {
      if (socket) {
        return;
      }
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      socket = new WebSocket(`${protocol}//${window.location.host}/ws/events`);
      socket.onopen = () => {
        this.connected = true;
      };
      socket.onclose = () => {
        this.connected = false;
        socket = null;
        if (reconnectTimer !== null) {
          window.clearTimeout(reconnectTimer);
        }
        reconnectTimer = window.setTimeout(() => {
          reconnectTimer = null;
          this.connectEvents();
        }, 3000);
      };
      socket.onerror = () => {
        this.connected = false;
      };
      socket.onmessage = (event) => {
        try {
          const payload = JSON.parse(event.data as string) as {
            type?: string;
            message?: string;
          };
          if (payload.type === 'wechat.capture.progress') {
            this.wechatProgress = payload.message || '';
          } else if (payload.type === 'file.ingested') {
            if (fileRefreshTimer !== null) {
              window.clearTimeout(fileRefreshTimer);
            }
            fileRefreshTimer = window.setTimeout(() => {
              fileRefreshTimer = null;
              void this.loadFiles();
              void this.loadWechatSessions();
            }, 250);
          } else if (payload.type === 'file.updated') {
            // 图片分析完成/调整变化：只刷新文件列表，让缩略图和状态点更新。
            if (fileRefreshTimer !== null) {
              window.clearTimeout(fileRefreshTimer);
            }
            fileRefreshTimer = window.setTimeout(() => {
              fileRefreshTimer = null;
              void this.loadFiles();
            }, 250);
          } else if (payload.type === 'print.updated') {
            // 打印队列清空/失败：刷新任务记录和打印机状态。
            void this.loadJobs();
            void this.refreshStatus();
          }
        } catch {
          // 忽略非 JSON 消息
        }
      };
    },

    disconnectEvents(): void {
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (fileRefreshTimer !== null) {
        window.clearTimeout(fileRefreshTimer);
        fileRefreshTimer = null;
      }
      socket?.close();
      socket = null;
      this.connected = false;
    },
  },
});

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  return error instanceof Error ? error.message : String(error);
}
