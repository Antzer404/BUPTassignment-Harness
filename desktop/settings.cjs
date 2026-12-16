const {contextBridge,ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('modelSettings', {
  read: () => ipcRenderer.invoke('model-read'),
  save: data => ipcRenderer.invoke('model-save', data)
});
