import { defineStore } from 'pinia';
import { api, ApiError } from '../api/client';
import type { PrintSubmitPayload } from '../api/client';
import type {
  AgentReply,
  ChatMessage,
  FileItem,
  PendingImageReview,
  PrintJob,
  PrintOptions,
  PrinterInfo,
  SystemStatus,
} from '../types';

let socket: WebSocket | null = null;
let reconnectTimer: number | null = null;
let fileRefreshTimer: number | null = null;
let captureOverlayActive = false;

function localId(): string {
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function printResultText(job: PrintJob): string {
  if (job.status === 'failed') {
    return job.error || '打印没有成功，请检查打印机后重试。';
  }
  return '';
}

function isPendingStatus(status: string | undefined): boolean {
  return status === 'queued' || status === 'reviewing' || status === 'optimizing';
}

interface PendingPrintState extends PendingImageReview {
  kind: 'direct' | 'submit';
  options: PrintOptions;
  payload?: PrintSubmitPayload;
  idempotencyKey?: string;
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
    hiddenImageCount: 0,
    showAllImages: false,
    // 打印时还有图片在 AI 整理：弹窗让用户选“等待/直接打印”。
    pendingPrint: null as PendingPrintState | null,
    pendingPrintWaiting: false,
    pendingPrintProgress: '',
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
    hiddenImages(state): number {
      return state.showAllImages ? 0 : state.hiddenImageCount;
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
        this.refreshStatus(),
        this.loadHistory(),
      ]);
      this.connectEvents();
    },

    async loadFiles(): Promise<void> {
      this.filesLoading = true;
      try {
        const data = await api.listFiles(50, this.showAllImages);
        this.files = data.files;
        this.hiddenImageCount = data.hidden_image_count;
        if (!this.selectedId || !data.files.some((file) => file.id === this.selectedId)) {
          this.selectedId = data.files[0]?.id ?? '';
        }
      } catch (error) {
        this.error = error instanceof Error ? error.message : String(error);
      } finally {
        this.filesLoading = false;
      }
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

    async submitReply(reply: AgentReply, allowPending = false): Promise<void> {
      const token = reply.confirmation_token;
      const options = reply.options;
      if (!token || !options) {
        return;
      }
      const payload: PrintSubmitPayload = {
        session_id: this.sessionId,
        file_ids: reply.file_ids,
        options,
        confirmation_token: token,
        idempotency_key: token,
        allow_pending: allowPending,
      };
      this.loading = true;
      this.error = '';
      try {
        const job = await api.submitPrint(payload);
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
        this.pendingPrint = null;
        await Promise.allSettled([this.loadFiles(), this.refreshStatus(), this.loadJobs()]);
      } catch (error) {
        const pending = error instanceof ApiError ? error.pendingReview() : null;
        if (pending) {
          this.pendingPrint = {
            ...pending,
            kind: 'submit',
            options,
            payload,
          };
          this.error = pending.message;
          return;
        }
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
      allowPending = false,
    ): Promise<string | null> {
      const ids = fileIds.filter(Boolean);
      if (!ids.length) {
        this.error = '请先选择一个文件。';
        return this.error;
      }
      this.loading = true;
      this.error = '';
      const key = `direct-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      try {
        const job = await api.printDirect(ids, options, key, allowPending);
        const content = printResultText(job);
        if (content) {
          this.error = content;
        }
        this.pendingPrint = null;
        await Promise.allSettled([
          this.loadFiles(),
          this.refreshStatus(),
          this.loadJobs(),
        ]);
        return content || null;
      } catch (error) {
        const pending = error instanceof ApiError ? error.pendingReview() : null;
        if (pending) {
          this.pendingPrint = {
            ...pending,
            kind: 'direct',
            options,
            idempotencyKey: key,
          };
          this.error = pending.message;
          return pending.message;
        }
        this.error = error instanceof Error ? error.message : String(error);
        return this.error;
      } finally {
        this.loading = false;
      }
    },

    async retryPendingPrint(allowPending: boolean): Promise<void> {
      const current = this.pendingPrint;
      if (!current || this.pendingPrintWaiting || this.loading) {
        return;
      }
      this.error = '';
      this.loading = true;
      try {
        if (current.kind === 'direct') {
          const job = await api.printDirect(
            current.file_ids,
            current.options,
            current.idempotencyKey,
            allowPending,
          );
          const content = printResultText(job);
          if (content) {
            this.error = content;
          }
        } else if (current.payload) {
          const job = await api.submitPrint({
            ...current.payload,
            allow_pending: allowPending,
          });
          const content = printResultText(job);
          if (content) {
            this.error = content;
          }
        }
        this.pendingPrint = null;
        this.lastReply = null;
        await Promise.allSettled([this.loadFiles(), this.refreshStatus(), this.loadJobs()]);
      } catch (error) {
        const pending = error instanceof ApiError ? error.pendingReview() : null;
        if (pending) {
          this.pendingPrint = { ...current, ...pending };
          this.error = pending.message;
          return;
        }
        this.error = error instanceof Error ? error.message : String(error);
        this.pendingPrint = null;
      } finally {
        this.loading = false;
      }
    },

    async waitPendingPrint(): Promise<void> {
      const current = this.pendingPrint;
      if (!current || this.pendingPrintWaiting || this.loading) {
        return;
      }
      this.pendingPrintWaiting = true;
      this.error = '';
      this.pendingPrintProgress = '正在等 AI 整理图片…';
      try {
        const deadline = Date.now() + 180_000;
        while (Date.now() < deadline) {
          const data = await api.listFiles(200, true);
          const byId = new Map(data.files.map((file) => [file.id, file]));
          const stillPending = current.file_ids.filter((id) =>
            isPendingStatus(byId.get(id)?.image?.ai_status),
          );
          this.pendingPrintProgress = stillPending.length
            ? `还有 ${stillPending.length} 张在整理…`
            : '整理完成，正在提交打印…';
          if (!stillPending.length) {
            const printable = current.file_ids.filter((id) => {
              const file = byId.get(id);
              if (!file) {
                return false;
              }
              return (
                file.image?.verdict !== 'other' &&
                file.status !== 'deleted' &&
                file.status !== 'failed'
              );
            });
            if (!printable.length) {
              this.error = '这些图片不是学习内容，已取消打印。';
              this.pendingPrint = null;
              return;
            }
            if (printable.length !== current.file_ids.length) {
              this.error = '有图片不是学习内容，已自动跳过。';
            }
            this.pendingPrint = { ...current, file_ids: printable };
            this.pendingPrintWaiting = false;
            await this.retryPendingPrint(false);
            return;
          }
          await new Promise((resolve) => window.setTimeout(resolve, 1000));
        }
        this.error = 'AI 整理还没完成；可以先按当前效果打印。';
      } catch (error) {
        this.error = error instanceof Error ? error.message : String(error);
      } finally {
        this.pendingPrintWaiting = false;
        this.pendingPrintProgress = '';
      }
    },

    cancelPendingPrint(): void {
      this.pendingPrint = null;
      this.pendingPrintWaiting = false;
      this.pendingPrintProgress = '';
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
            ok?: boolean;
          };
          if (payload.type === 'wechat.capture.started') {
            captureOverlayActive = true;
            this.wechatProgress = payload.message || '正在接管电脑…';
            window.didiDesktop?.setCaptureOverlay?.({
              state: 'armed',
              title: '准备接管电脑',
              detail: '请松开鼠标键盘，3 秒后开始',
              seconds: 3,
            });
          } else if (payload.type === 'wechat.capture.progress') {
            this.wechatProgress = payload.message || '';
            if (captureOverlayActive) {
              window.didiDesktop?.setCaptureOverlay?.({
                state: 'running',
                title: 'AI 正在接管电脑',
                detail: payload.message || '请勿操作鼠标键盘',
              });
            }
          } else if (payload.type === 'wechat.capture.finished') {
            captureOverlayActive = false;
            this.wechatProgress = '';
            window.didiDesktop?.setCaptureOverlay?.({
              state: payload.ok ? 'done' : 'error',
              title: payload.ok ? '读取完成' : '读取未完成',
              detail: payload.ok
                ? '可以继续使用电脑了'
                : payload.message || '请重试',
            });
          } else if (payload.type === 'file.ingested') {
            if (fileRefreshTimer !== null) {
              window.clearTimeout(fileRefreshTimer);
            }
            fileRefreshTimer = window.setTimeout(() => {
              fileRefreshTimer = null;
              void this.loadFiles();
            }, 250);
          } else if (payload.type === 'file.updated') {
            // AI 识别/整理状态变化：刷新文件列表和预览。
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
