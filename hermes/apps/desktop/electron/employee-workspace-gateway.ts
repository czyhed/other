import path from 'node:path'

import { PROFILE_ID_ARG_RE } from '../../shared/src/profile-id'

import { ensureLocalGateway, reservedHome, routedGatewayEndpoint } from './local-gateway'

interface AttachResult { code: number; stdout: string; stderr?: string }

/** The login supervisor owns this workspace's gateway. Electron holds only its endpoint,
 * never an ensure/start capability. A bot gets a named ticket on that same control socket. */
export class EmployeeWorkspaceGateway {
  private owner?: ReturnType<typeof ensureLocalGateway>
  private paused?: Promise<void>
  private release?: () => void

  constructor(private readonly home: string, private readonly run: (args: string[]) => Promise<AttachResult>) {}

  pause() {
    this.owner = undefined
    this.paused ??= new Promise(resolve => { this.release = resolve })
  }

  restore() {
    this.paused = undefined
    this.release?.()
    this.release = undefined
  }

  private async attach() {
    const descriptor = await ensureLocalGateway(() => this.run(['--profile', 'default', 'gateway', 'attach', '--json']))
    const endpoint = descriptor.gatewayEndpoint
    if (endpoint.profile_id !== await reservedHome(this.home) || (endpoint.control_home && endpoint.control_home !== endpoint.profile_id)) {
      throw new Error('Gateway owner does not belong to this employee workspace.')
    }
    return descriptor
  }

  async connect(profile: string, connectionId?: string | null) {
    if (connectionId && connectionId !== 'local') {throw new Error('Only the employee workspace gateway can be connected.')}
    if (!PROFILE_ID_ARG_RE.test(profile) || profile === 'current') {throw new Error('Invalid employee workspace profile.')}
    while (this.paused) {await this.paused}
    const pending = this.owner ??= this.attach()
    let descriptor: Awaited<typeof pending>
    try {
      descriptor = await pending
    } catch (error) {
      if (this.owner === pending) {this.owner = undefined}
      throw error
    }
    const endpoint = routedGatewayEndpoint(descriptor.gatewayEndpoint, profile, this.home)
    if (endpoint.profile_id !== descriptor.gatewayEndpoint.profile_id) {
      let actual: string
      try {
        actual = await reservedHome(endpoint.profile_id)
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'ENOENT') {throw error}
        throw new Error(`Profile '${profile}' does not exist in this employee workspace.`)
      }
      // A linked profile may be valid in personal Desktop, but login cannot authorize another workspace.
      if (actual !== path.join(descriptor.gatewayEndpoint.profile_id, 'profiles', profile)) {
        throw new Error('Profile home does not belong to this employee workspace.')
      }
    }
    if (this.owner !== pending) {throw new Error('Employee login changed during gateway attachment.')}
    return { ...descriptor, gatewayEndpoint: endpoint, profile, loginOwned: true }
  }
}
