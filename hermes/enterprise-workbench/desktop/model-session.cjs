const {UserError, request} = require('./auth.cjs');
const validAlias = x => typeof x === 'string' && /^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/.test(x);
function readModelSession(data, workspace) {
  if (data?.workspace_id !== workspace) throw new UserError('企业模型工作区不匹配，请重新扫码。');
  const {model,models,access_token,expires_in}=data;
  if (!Array.isArray(models) || !models.length || models.length>64 || !models.every(validAlias) ||
      new Set(models).size!==models.length || !models.includes(model) || typeof access_token!=='string' ||
      !/^[A-Za-z0-9_-]{43}$/.test(access_token) || !Number.isSafeInteger(expires_in) || expires_in<=0)
    return null;
  return {model,models,access_token,expires_in};
}
async function acquireModel(origin,token,workspace) {
  let data;
  try { data=await request(origin,'/model/v1/session',{token,method:'POST'}); }
  catch (err) {
    if (err.status===401 || err.status===403) throw err;
    return null;
  }
  return readModelSession(data,workspace);
}
module.exports={acquireModel,readModelSession};
