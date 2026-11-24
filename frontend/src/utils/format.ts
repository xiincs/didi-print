import type { PrinterState } from '../types';

export function formatTime(iso: string | null | undefined): string {
  if (!iso) {
    return '—';
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return '—';
  }
  return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) {
    return '—';
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return '—';
  }
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export const printerStateText: Record<PrinterState, string> = {
  online: '在线',
  offline: '脱机',
  paper_out: '缺纸',
  jammed: '卡纸',
  toner_low: '墨粉低',
  error: '故障',
  unknown: '状态未知',
};

export function printerTone(state: PrinterState | undefined): 'ok' | 'warn' | 'bad' {
  if (state === 'online') {
    return 'ok';
  }
  if (state === 'toner_low' || state === 'unknown' || state === undefined) {
    return 'warn';
  }
  return 'bad';
}

export const jobStatusText: Record<string, string> = {
  created: '已创建',
  submitted: '已发送',
  cancelled: '已取消',
  completed: '已完成',
  failed: '失败',
  unknown: '状态未知',
};
