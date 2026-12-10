const {contextBridge, ipcRenderer} = require('electron');

contextBridge.exposeInMainWorld('employeeLogin', {
  notice: () => ipcRenderer.invoke('workbench:login-notice'),
  start: () => ipcRenderer.send('workbench:login-click'),
});
