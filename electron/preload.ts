import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('didiDesktop', {
  getRuntimeInfo: () => ipcRenderer.invoke('app:get-runtime'),
  quit: () => ipcRenderer.invoke('app:quit'),
});
