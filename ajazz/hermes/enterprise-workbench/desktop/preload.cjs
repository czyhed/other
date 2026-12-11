const {contextBridge,ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('workbench', Object.freeze({
  status:()=>ipcRenderer.invoke('workbench:status'),
  login:()=>ipcRenderer.invoke('workbench:login'),
  enter:()=>ipcRenderer.invoke('workbench:enter'),
  logout:()=>ipcRenderer.invoke('workbench:logout')
}));
