const {app, BrowserWindow, Menu, dialog, ipcMain, safeStorage, session} = require('electron');
const {spawn} = require('node:child_process');
const {randomBytes} = require('node:crypto');
const path = require('node:path');
const fs = require('node:fs');
const readline = require('node:readline');
const {setTimeout: delay} = require('node:timers/promises');

const smoke = process.argv.includes('--yeming-smoke') && process.env.CI === 'true';
if (smoke) app.setPath('userData', fs.mkdtempSync(path.join(app.getPath('temp'), 'yeming-smoke-')));
const home = app.getPath('userData');
const configFile = path.join(home,'model.bin');
let config = {};
let engine, main, settings, quitting = false;
if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => { main?.restore(); main?.focus(); });
  app.on('before-quit', () => {
    quitting = true;
    engine?.stdin.end();
  });
  app.on('window-all-closed', () => app.quit());
  app.whenReady().then(start).catch(error => {
    dialog.showErrorBox('页鸣启动失败', error.message);
    app.quit();
  });
}

function configure() {
  if (settings) return settings.focus();
  settings = new BrowserWindow({parent:main, modal:true, width:530, height:690,
    resizable:true, autoHideMenuBar:true, webPreferences:{preload:path.join(__dirname,'settings.cjs'),sandbox:true}});
  if (process.platform === 'win32') settings.removeMenu();
  settings.on('closed', () => { settings = null; });
  settings.loadFile(path.join(__dirname,'settings.html'));
}

ipcMain.handle('model-read', event => {
  if (!settings || event.sender !== settings.webContents) return {};
  const {key, ...visible} = config;
  return {...visible, hasKey:Boolean(key)};
});

ipcMain.handle('model-save', (event, value) => {
  if (!settings || event.sender !== settings.webContents || event.senderFrame !== settings.webContents.mainFrame) return;
  if (value) {
    if (!value.key && config.key && value.url === config.url) value.key = config.key;
    if (!value.key || !value.model || !value.url.startsWith('https://')) throw Error('请重新输入密钥');
    if (!safeStorage.isEncryptionAvailable()) throw Error('系统凭据存储不可用');
    fs.writeFileSync(configFile, safeStorage.encryptString(JSON.stringify(value)), {mode:0o600});
  } else fs.rmSync(configFile, {force:true});
  app.relaunch();
  app.quit();
});

async function start() {

  if (fs.existsSync(configFile)) {
    try { config = JSON.parse(safeStorage.decryptString(fs.readFileSync(configFile))); }
    catch { dialog.showErrorBox('无法读取模型设置','将以离线模式打开，请在「页鸣 → 模型设置」重新配置。'); }
  }
  const token = randomBytes(32).toString('hex');
  const exe = path.join(process.resourcesPath,'engine',process.platform === 'win32' ? 'engine.exe' : 'engine');
  engine = spawn(exe, [], {windowsHide:true, cwd:home, env:{...process.env, PYTHONUTF8:'1'}});
  engine.stdin.on('error', () => {});
  const port = await new Promise((resolve,reject) => {
    const timeout = setTimeout(() => reject(Error('引擎启动超时')),90000);
    engine.once('error', reject);
    engine.once('exit', code => {
      if (!quitting) {
        dialog.showErrorBox('页鸣','本地引擎已停止（'+code+'），请重新启动。');
        app.quit();
      }
    });
    readline.createInterface({input:engine.stdout}).on('line', line => {
      if (/^PORT=\d+$/.test(line)) { clearTimeout(timeout); resolve(Number(line.slice(5))); }
    });
    engine.stdin.write(JSON.stringify({...config,token,runs:path.join(home,'runs')})+'\n');
  });
  const origin = 'http://127.0.0.1:'+port;
  session.defaultSession.webRequest.onBeforeSendHeaders((details,cb) => {
    if (new URL(details.url).origin === origin) details.requestHeaders['X-Yeming'] = token;
    cb({requestHeaders:details.requestHeaders});
  });
  for (let i=0; i<150; i++) {
    try {
      const resp = await fetch(origin+'/api/health',{headers:{'X-Yeming':token},signal:AbortSignal.timeout(1500)});
      if (resp.ok) break;
    } catch {}
    if (i===149) throw Error('本地服务没有响应');
    await delay(200);
  }
  const prefsFile = path.join(home,'preferences.json');
  let prefs = {};
  try { prefs = JSON.parse(fs.readFileSync(prefsFile, 'utf8')); } catch {}
  ipcMain.on('workspace-defaults', event => { event.returnValue = prefs; });
  ipcMain.on('workspace-preference', (event, key, value) => {
    if (event.sender === main?.webContents && ['enterSend','reopen'].includes(key)) {
      prefs[key] = Boolean(value);
      fs.writeFileSync(prefsFile, JSON.stringify(prefs));
    }
  });
  ipcMain.on('workspace-settings', event => {
    if (event.sender === main?.webContents && event.senderFrame === main.webContents.mainFrame) configure();
  });
  ipcMain.on('workspace-files', event => {
    if (event.sender === main?.webContents && event.senderFrame === main.webContents.mainFrame)
      require('electron').shell.openPath(path.join(home,'runs'));
  });
  Menu.setApplicationMenu(process.platform === 'win32' ? null : Menu.buildFromTemplate([
    {label:'页鸣',submenu:[
      {label:'模型设置…',accelerator:'CmdOrCtrl+,',click:configure},
      {label:'打开作品目录',click:()=>require('electron').shell.openPath(path.join(home,'runs'))},
      {type:'separator'}, {role:'quit',label:'退出页鸣'}]},
    {role:'editMenu',label:'编辑'}, {role:'viewMenu',label:'视图'}
  ]));
  main = new BrowserWindow({width:1440,height:940,minWidth:860,minHeight:640,
    title:'页鸣',backgroundColor:'#f5f6fa',webPreferences:{sandbox:true,contextIsolation:true,preload:path.join(__dirname,'bridge.cjs')}});
  if (process.platform === 'win32') {
    main.removeMenu();
    main.webContents.on('before-input-event', (event, input) => {
      if (input.type === 'keyDown' && input.control && input.key === ',') { event.preventDefault(); configure(); }
    });
  }
  main.webContents.on('will-navigate',(event,url) => {
    if (new URL(url).origin !== origin) event.preventDefault();
  });
  main.webContents.setWindowOpenHandler(({url}) =>
    ({action: url.startsWith(origin+'/api/artifacts/') ? 'allow' : 'deny'}));
  main.on('closed', () => app.quit());
  await main.loadURL(origin);
  if (smoke) {
    const ready = await main.webContents.executeJavaScript(`
      (async () => document.querySelector('.brand-mark')?.naturalWidth > 0 &&
        document.querySelector('#promptInput') !== null &&
        (await fetch('/api/health')).ok)()
    `);
    if (!ready) throw Error('Desktop UI did not initialize');
    if (process.platform === 'win32' && main.isMenuBarVisible()) throw Error('Unexpected menu bar');
    await main.webContents.executeJavaScript(`
      document.querySelector('[data-show="preferences"]').click();
      document.querySelector('#preferences [data-config]').click();
    `);
    for (let i=0; i<100 && (!settings || settings.webContents.isLoading()); i++) await delay(100);
    const configured = await settings?.webContents.executeJavaScript(
      "Boolean(document.querySelector('#review') && window.modelSettings?.read)");
    if (!configured) throw Error('Desktop settings unavailable');
    console.log('Desktop settings opened from workspace');
    fs.writeFileSync(process.env.YEMING_READY, 'ready', {flag:'wx'});
    app.quit();
  }
}
