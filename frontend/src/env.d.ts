/// <reference types="vite/client" />

declare module '*.vue' {
  import type { DefineComponent } from 'vue';
  const component: DefineComponent<Record<string, unknown>, Record<string, unknown>, unknown>;
  export default component;
}

type CaptureOverlayState =
  | 'armed'
  | 'running'
  | 'paused'
  | 'done'
  | 'error'
  | 'hidden';

interface CaptureOverlayPayload {
  state: CaptureOverlayState;
  title?: string;
  detail?: string;
  message?: string;
  seconds?: number;
}

interface DidiDesktopApi {
  getRuntimeInfo(): Promise<{
    version: string;
    backendUrl: string;
    isDev: boolean;
    backendManaged: boolean;
  }>;
  quit(): Promise<void>;
  readClipboardText?(): Promise<string>;
  setCaptureOverlay?(payload: CaptureOverlayPayload): void;
}

interface Window {
  didiDesktop?: DidiDesktopApi;
}
