// Source-checkout macOS runtime. Only runtime paths and public policy enter the PM shell.
const path = require('node:path');
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');
const run = promisify(execFile);

function macRuntime(app) {
  const repo = path.resolve(__dirname, '../..');
  const desktop = path.join(repo, 'apps/desktop');
  const root = path.join(app.getPath('appData'), 'Enterprise Workbench');
  const config = process.argv.find(arg => arg.startsWith('--workbench-config='))?.slice('--workbench-config='.length);
  if (!config || !path.isAbsolute(config)) throw Error('Missing configuration');
  const shellEnv = {HOME:app.getPath('home'), PATH:'/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
    USER:process.env.USER, TMPDIR:app.getPath('temp'), LANG:'en_US.UTF-8'};
  app.setAppPath(desktop);
  return {root, config, desktop, supervisor:path.join(repo,'enterprise-workbench/runtime/owned_gateway.py'),
    async prepare(boot, workspace, signal) {
      const {stdout} = await run(path.join(repo, 'scripts/workbench/launch-macos.sh'),
        ['--prepare-employee', workspace, path.basename(boot.skills), JSON.stringify(boot.policy)],
        {cwd:repo, env:shellEnv, signal, maxBuffer:4*1024*1024});
      const {python, path:pmPath} = JSON.parse(stdout.trimEnd().split('\n').at(-1));
      return {python, env:{...shellEnv, PATH:pmPath+':/usr/bin:/bin:/usr/sbin:/sbin', PYTHONPATH:repo,
        HERMES_RUNTIME_DIR:path.join(root,'tools'), HERMES_DESKTOP_HERMES_ROOT:repo, HERMES_DESKTOP_PYTHON:python}};
    },
  };
}
module.exports = {macRuntime};
