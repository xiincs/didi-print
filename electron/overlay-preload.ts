import { contextBridge, ipcRenderer } from 'electron';

type OverlayPayload = {
  state?: 'armed' | 'running' | 'paused' | 'done' | 'error' | 'hidden';
  title?: string;
  detail?: string;
  message?: string;
  seconds?: number;
};

contextBridge.exposeInMainWorld('didiOverlay', {
  onState(callback: (payload: OverlayPayload) => void): void {
    if (typeof callback !== 'function') {
      return;
    }
    ipcRenderer.on('overlay:state', (_event, payload: OverlayPayload) => {
      callback(payload);
    });
  },
});
