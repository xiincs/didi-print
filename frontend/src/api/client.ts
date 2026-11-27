import type {
  AgentReply,
  ChatMessage,
  ContentRender,
  CustomChatResult,
  CustomDocument,
  CustomPrompt,
  FileItem,
  FilePages,
  ImageAdjustmentPatch,
  ImageReport,
  PoemHit,
  PoemOptions,
  PoemSearchResult,
  PrintJob,
  PrintOptions,
  PrinterInfo,
  SystemStatus,
  WechatDetection,
  WechatSessions,
  WechatTextCaptureResult,
} from '../types';

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

function detailToText(detail: unknown): string {
  if (typeof detail === 'string') {
    return detail;
  }
  if (Array.isArray(detail)) {
    return detail
      .map((item) => (typeof item === 'object' && item && 'msg' in item ? String(item.msg) : String(item)))
      .join('；');
  }
  return '请求失败，请稍后重试。';
}

async function responseError(response: Response): Promise<ApiError> {
  let message = `请求失败（${response.status}）`;
  try {
    const payload = (await response.json()) as { detail?: unknown };
    if (payload.detail !== undefined) {
      message = detailToText(payload.detail);
    }
  } catch {
    // 保留默认消息
  }
  return new ApiError(message, response.status);
}

function offlineError(): ApiError {
  return new ApiError('连不上打印助手，请确认电脑上的服务还在运行。', 0);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        ...(init?.headers || {}),
      },
    });
  } catch {
    throw offlineError();
  }
  if (!response.ok) {
    throw await responseError(response);
  }
  return (await response.json()) as T;
}

export interface PrintSubmitPayload {
  session_id: string;
  file_ids: string[];
  options: PrintOptions;
  confirmation_token: string;
  idempotency_key?: string;
}

export const api = {
  async listFiles(limit = 50, includeAllImages = false): Promise<FileItem[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (includeAllImages) {
      params.set('include_all_images', 'true');
    }
    const data = await request<{ files: FileItem[] }>(`/api/files?${params.toString()}`);
    return data.files;
  },

  async uploadFile(file: File): Promise<FileItem> {
    const form = new FormData();
    form.append('file', file);
    let response: Response;
    try {
      response = await fetch('/api/files/upload', { method: 'POST', body: form });
    } catch {
      throw offlineError();
    }
    if (!response.ok) {
      throw await responseError(response);
    }
    return (await response.json()) as FileItem;
  },

  async wechatSessions(): Promise<WechatSessions> {
    return request<WechatSessions>('/api/wechat/sessions');
  },

  async wechatDetection(): Promise<WechatDetection> {
    return request<WechatDetection>('/api/wechat/detection');
  },

  async rescanWechat(): Promise<WechatDetection> {
    return request<WechatDetection>('/api/wechat/rescan', { method: 'POST' });
  },

  async setAcceptedSessions(keys: string[]): Promise<WechatSessions> {
    return request<WechatSessions>('/api/wechat/sessions/accepted', {
      method: 'PUT',
      body: JSON.stringify({ keys }),
    });
  },

  async filePages(fileId: string): Promise<FilePages> {
    return request<FilePages>(`/api/files/${fileId}/pages`);
  },

  filePageUrl(
    fileId: string,
    page: number,
    width?: number,
    variant?: 'processed' | 'original',
    revision?: string,
  ): string {
    const params = new URLSearchParams();
    if (width) {
      params.set('width', String(width));
    }
    if (variant) {
      params.set('variant', variant);
    }
    if (revision) {
      params.set('v', revision);
    }
    const query = params.size ? `?${params.toString()}` : '';
    return `/api/files/${fileId}/pages/${page}${query}`;
  },

  async imageReport(fileId: string): Promise<ImageReport> {
    return request<ImageReport>(`/api/files/${fileId}/image-report`);
  },

  async patchImageAdjustment(
    fileId: string,
    patch: ImageAdjustmentPatch,
  ): Promise<ImageReport> {
    return request<ImageReport>(`/api/files/${fileId}/image-adjustment`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    });
  },

  async systemStatus(): Promise<SystemStatus> {
    return request<SystemStatus>('/api/system/status');
  },

  async printers(): Promise<PrinterInfo> {
    return request<PrinterInfo>('/api/printers');
  },

  async chat(message: string, sessionId: string): Promise<AgentReply> {
    return request<AgentReply>('/api/chat', {
      method: 'POST',
      body: JSON.stringify({ message, session_id: sessionId }),
    });
  },

  async chatHistory(sessionId: string): Promise<ChatMessage[]> {
    const data = await request<{ messages: ChatMessage[] }>(
      `/api/chat/history?session_id=${encodeURIComponent(sessionId)}`,
    );
    return data.messages;
  },

  async resetChat(sessionId: string): Promise<void> {
    await request(`/api/chat/reset?session_id=${encodeURIComponent(sessionId)}`, { method: 'POST' });
  },

  async printJobs(limit = 50): Promise<PrintJob[]> {
    return request<PrintJob[]>(`/api/print/jobs?limit=${limit}`);
  },

  async submitPrint(payload: PrintSubmitPayload): Promise<PrintJob> {
    return request<PrintJob>('/api/print/jobs', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async printDirect(
    fileIds: string[],
    options: PrintOptions,
    idempotencyKey?: string,
  ): Promise<PrintJob> {
    return request<PrintJob>('/api/print/jobs/direct', {
      method: 'POST',
      body: JSON.stringify({
        file_ids: fileIds,
        options,
        idempotency_key: idempotencyKey ?? null,
      }),
    });
  },

  async cancelJob(jobId: string): Promise<PrintJob> {
    return request<PrintJob>(`/api/print/jobs/${jobId}/cancel`, { method: 'POST' });
  },

  async searchPoems(query: string): Promise<PoemSearchResult> {
    return request<PoemSearchResult>('/api/content/poems/search', {
      method: 'POST',
      body: JSON.stringify({ query }),
    });
  },

  async renderPoem(poem: PoemHit, options: PoemOptions): Promise<ContentRender> {
    return request<ContentRender>('/api/content/poems/render', {
      method: 'POST',
      body: JSON.stringify({ poem, options }),
    });
  },

  async printRender(renderId: string, options: PrintOptions): Promise<PrintJob> {
    return request<PrintJob>(`/api/content/renders/${renderId}/print`, {
      method: 'POST',
      body: JSON.stringify({ options }),
    });
  },

  async customChat(
    message: string,
    currentDocument: CustomDocument | null,
  ): Promise<CustomChatResult> {
    return request<CustomChatResult>('/api/content/custom/chat', {
      method: 'POST',
      body: JSON.stringify({
        message,
        current_document: currentDocument,
      }),
    });
  },

  async captureWechatText(): Promise<WechatTextCaptureResult> {
    return request<WechatTextCaptureResult>('/api/content/wechat-text/capture', {
      method: 'POST',
    });
  },

  async customPrompt(): Promise<CustomPrompt> {
    return request<CustomPrompt>('/api/settings/custom-prompt');
  },

  async saveCustomPrompt(prompt: string): Promise<CustomPrompt> {
    return request<CustomPrompt>('/api/settings/custom-prompt', {
      method: 'PUT',
      body: JSON.stringify({ prompt }),
    });
  },
};
