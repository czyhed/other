import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'

import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { EmployeeWorkspaceGateway } from './employee-workspace-gateway'
import { nativeGatewayHttpHeaders } from './local-gateway'

let home: string
beforeEach(async () => {
  home = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'employee-workspace-')))
  await fs.mkdir(path.join(home, 'profiles', 'employee'), { recursive: true })
})
afterEach(async () => { await fs.rm(home, { recursive: true, force: true }) })

function ready(instance: string, root = home) {
  return { code: 0, stdout: JSON.stringify({ state: 'ready', ticket: 'unused-cli-ticket', endpoint: {
    profile_id: root, instance_id: instance, authority_epoch: 1, runtime_protocol: 1,
    api_origin: 'http://127.0.0.1:6132', capabilities: ['session-authority-v1'], supervisor: 'manual'
  } }) }
}

it('attaches once to the workspace root and scopes existing and newly created bots without another CLI', async () => {
  const run = vi.fn(async (_args: string[]) => ready('first'))
  const workspace = new EmployeeWorkspaceGateway(home, run)
  await fs.mkdir(path.join(home, 'profiles', 'existing'))
  const [ordinary, existing] = await Promise.all([workspace.connect('employee'), workspace.connect('existing', 'local')])
  await fs.mkdir(path.join(home, 'profiles', 'new-bot'))
  const created = await workspace.connect('new-bot')
  for (const [descriptor, profile] of [[ordinary, 'employee'], [existing, 'existing'], [created, 'new-bot']] as const) {
    expect(descriptor.profile).toBe(profile)
    expect(descriptor.gatewayEndpoint).toMatchObject({ instance_id: 'first', control_home: home, profile_id: path.join(home, 'profiles', profile) })
    expect(JSON.stringify(descriptor)).not.toContain('unused-cli-ticket')
  }
  expect(run.mock.calls).toEqual([[['--profile', 'default', 'gateway', 'attach', '--json']]])
})

it('rejects foreign registry routes, workspace owners and missing profiles instead of falling back', async () => {
  const run = vi.fn(async (_args: string[]) => ready('other', path.dirname(home)))
  const workspace = new EmployeeWorkspaceGateway(home, run)
  await expect(workspace.connect('employee', 'old-remote')).rejects.toThrow(/workspace/i)
  expect(run).not.toHaveBeenCalled()
  await expect(workspace.connect('employee')).rejects.toThrow(/workspace/i)
  run.mockResolvedValue(ready('local'))
  await expect(workspace.connect('https://example.invalid/')).rejects.toThrow(/profile/i)
  await expect(workspace.connect('missing')).rejects.toThrow(/does not exist/i)
  expect((await workspace.connect('employee')).gatewayEndpoint.instance_id).toBe('local')
})

it('does not authorize renderer REST actions that replace or stop the login-owned gateway', async () => {
  const workspace = new EmployeeWorkspaceGateway(home, async () => ready('local'))
  const descriptor = await workspace.connect('employee')
  for (const verb of ['start', 'restart', 'stop']) {
    const url = `${descriptor.baseUrl}/api/gateway/${verb}/?profile=employee`
    await expect(nativeGatewayHttpHeaders(descriptor, url, home, 'POST')).rejects.toThrow(/login/i)
  }
})

it('waits for re-login and refuses an old in-flight attach even after the replacement is live', async () => {
  let finish!: (result: ReturnType<typeof ready>) => void
  const run = vi.fn(async (_args: string[]) => ready('replacement'))
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const workspace = new EmployeeWorkspaceGateway(home, run)
  const old = workspace.connect('employee')
  await vi.waitFor(() => expect(run).toHaveBeenCalledTimes(1))
  workspace.pause()
  const retry = workspace.connect('employee', 'local')
  await Promise.resolve()
  expect(run).toHaveBeenCalledTimes(1)
  workspace.restore()
  expect((await retry).gatewayEndpoint.instance_id).toBe('replacement')
  finish(ready('expired'))
  await expect(old).rejects.toThrow(/login/i)
  expect((await workspace.connect('employee')).gatewayEndpoint.instance_id).toBe('replacement')
  expect(run).toHaveBeenCalledTimes(2)
})
