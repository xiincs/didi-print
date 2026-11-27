/// <reference types="vite/client" />

declare module '*.vue' {
  import type { DefineComponent } from 'vue';
  const component: DefineComponent<Record<string, unknown>, Record<string, unknown>, unknown>;
  export default component;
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
}

interface Window {
  didiDesktop?: DidiDesktopApi;
}
