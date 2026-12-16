const {contextBridge, ipcRenderer} = require('electron');
if (process.isMainFrame) {
  contextBridge.exposeInMainWorld('yeming', {
    defaults: ipcRenderer.sendSync('workspace-defaults'),
    preference: (key, value) => ipcRenderer.send('workspace-preference', key, value),
    settings: () => ipcRenderer.send('workspace-settings'),
    files: () => ipcRenderer.send('workspace-files')
  });
}
