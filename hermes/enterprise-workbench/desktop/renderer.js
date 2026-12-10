const $=id=>document.getElementById(id);
const buttons=['login','enter','logout'];
let pending=false, lastError='', revision=0;
function render(result) {
  for (const id of buttons) $(id).disabled=true;
  if (!result.status) { $('notice').textContent=result.error; return; }
  const {displayName,locked,running,busy,notice}=result.status;
  $('heading').textContent=locked ? '工作台已占用' : displayName || '员工登录';
  $('detail').textContent=locked ? (running ? '请先在 Hermes 工作台中选择「退出」，再返回此处切换账号。' : '上次工作台可能仍在运行。请联系管理员确认后解除占用。') : displayName ? '已验证企业身份。确认是你的账号后，打开个人工作台。' : '请在系统浏览器中使用企业账号登录。';
  $('workspace').hidden=!displayName;
  $('workspace-id').textContent=result.status.workspaceId || '';
  $('assigned').textContent=(result.status.assigned || []).join('、') || '尚未分配';
  $('login').hidden=!!displayName || locked;
  $('enter').hidden=!displayName || locked;
  $('logout').hidden=!displayName || locked;
  for (const id of buttons) $(id).disabled=pending || busy || locked;
  $('notice').textContent=lastError || notice;
}
async function refresh() {
  const snapshot=revision;
  if (pending) return;
  const result=await window.workbench.status();
  if (snapshot===revision) render(result);
}
for (const id of buttons) $(id).addEventListener('click', async()=>{
  if (pending) return;
  pending=true; revision++; lastError='';
  for (const key of buttons) $(key).disabled=true;
  $('notice').textContent={login:'正在等待浏览器登录…',enter:'正在验证身份并打开工作台…',logout:'正在退出登录…'}[id];
  try {const result=await window.workbench[id](); lastError=result.error || '';}
  catch {lastError='无法连接登录窗口。请重新打开。';}
  finally {pending=false; await refresh();}
});
void refresh(); setInterval(refresh,1000);
