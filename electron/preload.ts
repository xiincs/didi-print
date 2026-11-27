import { contextBridge, ipcRenderer } from 'electron';

type CaptureOverlayState = 'armed' | 'running' | 'paused' | 'done' | 'error' | 'hidden';

interface CaptureOverlayPayload {
  state: CaptureOverlayState;
  title?: string;
  detail?: string;
  message?: string;
  seconds?: number;
}

contextBridge.exposeInMainWorld('didiDesktop', {
  getRuntimeInfo: () => ipcRenderer.invoke('app:get-runtime'),
  quit: () => ipcRenderer.invoke('app:quit'),
  readClipboardText: (): Promise<string> => ipcRenderer.invoke('app:read-clipboard-text'),
  setCaptureOverlay: (payload: CaptureOverlayPayload): void => {
    ipcRenderer.send('overlay:state', payload);
  },
});
