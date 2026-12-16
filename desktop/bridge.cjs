const {contextBridge, ipcRenderer} = require('electron');
if (process.isMainFrame) {
  contextBridge.exposeInMainWorld('yeming', {
    settings: () => ipcRenderer.send('workspace-settings'),
    files: () => ipcRenderer.send('workspace-files')
  });
}
