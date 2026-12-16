const {contextBridge,ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('modelSettings', {
  save: data => ipcRenderer.invoke('model-save', data)
});
