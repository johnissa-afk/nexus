import { Fragment, useCallback, useEffect, useState } from 'react'
import {
  CircleCheck, Eye, EyeOff, Network, Pencil, Radar, RefreshCw,
  ShieldAlert, ShieldCheck, TriangleAlert
} from 'lucide-react'

import { apiFetch } from './api'

const SEVERITY_CLASS = { high: 'red', medium: 'amber', low: 'cyan', info: 'muted' }

function formatWhen(value) {
  if (!value) return '—'

  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

function weakWifi(iface) {
  const auth = (iface.Authentication || '').toLowerCase()
  const cipher = (iface.Cipher || '').toLowerCase()
  return auth === 'open' || auth === 'wep' || auth === 'wpa-personal' || cipher.includes('tkip')
}

async function api(path, options) {
  const response = await apiFetch(path, options)
  const payload = await response.json().catch(() => ({}))

  if (!response.ok) {
    throw new Error(payload.detail || 'Request failed.')
  }

  return payload
}

export default function Security() {
  const [overview, setOverview] = useState(null)
  const [findings, setFindings] = useState([])
  const [findingTab, setFindingTab] = useState('open')
  const [devices, setDevices] = useState([])
  const [runs, setRuns] = useState([])
  const [scanning, setScanning] = useState(false)
  const [error, setError] = useState(null)
  const [target, setTarget] = useState('192.168.1.0/24')
  const [authorized, setAuthorized] = useState(false)
  const [portScan, setPortScan] = useState(null)
  const [portScanning, setPortScanning] = useState(false)
  const [portError, setPortError] = useState(null)
  const [editingDevice, setEditingDevice] = useState(null)
  const [deviceDraft, setDeviceDraft] = useState({ note: '', tags: '' })
  const [deviceError, setDeviceError] = useState(null)

  const load = useCallback(async () => {
    try {
      const [summary, found, deviceList, runList] = await Promise.all([
        api('/api/security'),
        api(`/api/security/findings?status=${findingTab}`),
        api('/api/security/devices'),
        api('/api/security/runs')
      ])

      setOverview(summary)
      setFindings(found.findings)
      setDevices(deviceList.devices)
      setRuns(runList.runs)
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }, [findingTab])

  useEffect(() => {
    load()
  }, [load])

  async function runScan() {
    setScanning(true)
    setError(null)

    try {
      await api('/api/security/scan', { method: 'POST' })
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setScanning(false)
    }
  }

  async function runPortScan(event) {
    event.preventDefault()
    setPortScanning(true)
    setPortError(null)
    setPortScan(null)

    try {
      const result = await api('/api/security/portscan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target, authorized })
      })

      setPortScan(result)
      await load()
    } catch (err) {
      setPortError(err.message)
      load()
    } finally {
      setPortScanning(false)
    }
  }

  async function setFindingStatus(id, status) {
    try {
      await api(`/api/security/findings/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status })
      })
      await load()
    } catch (err) {
      setError(err.message)
    }
  }

  async function updateDevice(mac, changes) {
    try {
      const updated = await api(`/api/security/devices/${encodeURIComponent(mac)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(changes)
      })
      await load()
      return updated
    } catch (err) {
      setError(err.message)
      return null
    }
  }

  function renameDevice(device) {
    const current = device.label || device.hostname || ''
    const label = window.prompt('Name for this device:', current)

    if (label !== null) updateDevice(device.mac, { label })
  }

  function startDeviceEdit(device) {
    setDeviceError(null)
    setEditingDevice(device.mac)
    setDeviceDraft({
      note: device.note || '',
      tags: (device.tags || []).join(', ')
    })
  }

  function cancelDeviceEdit() {
    setEditingDevice(null)
    setDeviceDraft({ note: '', tags: '' })
    setDeviceError(null)
  }

  async function saveDeviceEdit(event, device) {
    event.preventDefault()

    const updated = await updateDevice(device.mac, {
      note: deviceDraft.note.trim(),
      tags: deviceDraft.tags
        .split(',')
        .map(tag => tag.trim())
        .filter(Boolean)
    })

    if (updated) {
      setEditingDevice(null)
      setDeviceDraft({ note: '', tags: '' })
    } else {
      setDeviceError('Could not save this device. Check the backend log.')
    }
  }

  const counts = overview?.open_counts ?? { high: 0, medium: 0, low: 0, info: 0 }
  const scanned = Boolean(overview?.latest)
  const stale = Boolean(overview?.last_scan) && !scanned
  const latest = overview?.latest
  const level = counts.high > 0 ? 'red' : counts.medium > 0 ? 'amber' : 'green'
  const ports = latest?.ports?.ports ?? []
  const posture = latest?.posture
  const exposedCount = ports.filter(item => item.exposed).length
  const diff = overview?.last_scan?.diff
  const bitlocker = posture?.bitlocker
  const rdp = posture?.rdp
  const shares = posture?.shares
  const admins = posture?.admins
  const wifi = posture?.wifi
  const router = posture?.router
  const software = posture?.software

  return (
    <section className="monitor">
      <div className="monitor-head">
        <div>
          <div className="eyebrow">
            <ShieldCheck size={13} /> DEFENSIVE CHECKS
          </div>
          <h2>Cybersecurity Center</h2>
          <p className="monitor-sub">
            Read-only checks of this machine and your own network
          </p>
        </div>

        <div className="monitor-controls">
          <span className="muted">
            LAST SCAN {overview?.last_scan ? formatWhen(overview.last_scan.finished_at) : 'NEVER'}
          </span>
          <button type="button" className="ghost-btn" onClick={runScan} disabled={scanning}>
            <RefreshCw size={12} className={scanning ? 'spin' : ''} />
            {scanning ? ' SCANNING...' : ' RUN SCAN'}
          </button>
        </div>
      </div>

      {error && (
        <div className="health-banner red">
          <TriangleAlert size={16} /> <b>Error</b> <span>{error}</span>
        </div>
      )}

      <div className={`health-banner ${level}`}>
        {level === 'green' ? <CircleCheck size={16} /> : <ShieldAlert size={16} />}
        <b>
          {level === 'green'
            ? (overview?.last_scan ? 'No serious findings' : 'No scan yet')
            : level === 'red' ? 'High-severity findings' : 'Findings need review'}
        </b>
        <span>
          {overview?.last_scan
            ? `${overview.open_total} open · ${counts.high} high · ${counts.medium} medium · ${counts.low} low`
            : 'Run a scan to inspect ports, devices, and Windows protection.'}
        </span>
      </div>

      <div className="monitor-metrics">
        <article className="monitor-metric">
          <span>OPEN FINDINGS</span>
          <strong className={counts.high ? 'red' : ''}>{overview?.open_total ?? 0}</strong>
          <small>{counts.high} high · {counts.medium} medium</small>
        </article>
        <article className="monitor-metric">
          <span>LISTENING PORTS</span>
          <strong>{scanned ? ports.length : '—'}</strong>
          <small>{scanned ? `${exposedCount} reachable from network` : stale ? 'Run a scan to refresh' : 'Not scanned'}</small>
        </article>
        <article className="monitor-metric">
          <span>LAN DEVICES</span>
          <strong>{overview?.device_count ?? 0}</strong>
          <small className={overview?.untrusted_devices ? 'amber' : ''}>
            {overview?.untrusted_devices ?? 0} untrusted
          </small>
        </article>
        <article className="monitor-metric">
          <span>ESTABLISHED</span>
          <strong>{scanned ? latest.ports.established : '—'}</strong>
          <small>Active TCP connections</small>
        </article>
      </div>

      <div className="monitor-grid">
        <article className="panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">FINDINGS</span>
              <h3>Security findings</h3>
            </div>
            <div className="sec-tabs">
              {['open', 'dismissed', 'resolved'].map(tab => (
                <button
                  key={tab}
                  type="button"
                  className={findingTab === tab ? 'selected' : ''}
                  onClick={() => setFindingTab(tab)}
                >
                  {tab.toUpperCase()}
                </button>
              ))}
            </div>
          </div>

          {findings.length === 0 ? (
            <div className="sec-empty">No {findingTab} findings.</div>
          ) : (
            <ul className="alert-list">
              {findings.map(item => (
                <li key={item.id} className={`sec-finding ${SEVERITY_CLASS[item.severity]}`}>
                  <span className={`sev-badge ${SEVERITY_CLASS[item.severity]}`}>
                    {item.severity.toUpperCase()}
                  </span>
                  <div className="sec-finding-text">
                    <b>{item.title}</b>
                    <small>{item.detail}</small>
                  </div>
                  {item.status === 'open' && (
                    <button
                      type="button"
                      className="ghost-btn"
                      onClick={() => setFindingStatus(item.id, 'dismissed')}
                      title="Dismiss until the condition clears"
                    >
                      <EyeOff size={12} /> DISMISS
                    </button>
                  )}
                  {item.status === 'dismissed' && (
                    <button
                      type="button"
                      className="ghost-btn"
                      onClick={() => setFindingStatus(item.id, 'open')}
                    >
                      <Eye size={12} /> REOPEN
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </article>

        <article className="panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">WINDOWS PROTECTION</span>
              <h3>Posture</h3>
            </div>
          </div>

          {!posture ? (
            <div className="sec-empty">{stale ? "Details from the last scan were not kept by the earlier version. Run a scan to refresh." : "Run a scan to read protection status."}</div>
          ) : !posture.supported ? (
            <div className="sec-empty">{posture.error}</div>
          ) : !posture.ok ? (
            <div className="sec-empty">{posture.error}</div>
          ) : (
            <div className="sec-rows">
              {posture.firewall.map(profile => (
                <div className="sec-row" key={profile.Name}>
                  <span>Firewall · {profile.Name}</span>
                  <b className={profile.Enabled ? 'green' : 'red'}>
                    {profile.Enabled ? 'ON' : 'OFF'}
                  </b>
                </div>
              ))}
              {posture.antivirus?.length > 0 ? (
                posture.antivirus.map(item => (
                  <div className="sec-row" key={item.Name}>
                    <span>Antivirus · {item.Name}</span>
                    <b className={item.Enabled ? (item.UpToDate === false ? 'amber' : 'green') : 'muted'}>
                      {item.Enabled ? (item.UpToDate === false ? 'OUT OF DATE' : 'ACTIVE') : 'INACTIVE'}
                    </b>
                  </div>
                ))
              ) : posture.defender ? (
                <div className="sec-row">
                  <span>Defender real-time protection</span>
                  <b className={posture.defender.RealTimeProtectionEnabled ? 'green' : 'red'}>
                    {posture.defender.RealTimeProtectionEnabled ? 'ON' : 'OFF'}
                  </b>
                </div>
              ) : (
                <div className="sec-row">
                  <span>Antivirus</span>
                  <b className="muted">UNAVAILABLE</b>
                </div>
              )}
              <div className="sec-row">
                <span>Pending updates</span>
                <b className={posture.pending_updates > 0 ? 'amber' : ''}>
                  {posture.pending_updates ?? 'UNKNOWN'}
                </b>
              </div>

              {bitlocker && (
                bitlocker.error || !bitlocker.ok ? (
                  <div className="sec-row" title={bitlocker.error || ''}>
                    <span>BitLocker</span>
                    <b className="muted">
                      {bitlocker.error && bitlocker.available ? 'NEEDS ADMIN' : 'UNAVAILABLE'}
                    </b>
                  </div>
                ) : bitlocker.volumes?.length > 0 ? (
                  bitlocker.volumes.map(volume => (
                    <div className="sec-row" key={volume.MountPoint}>
                      <span>BitLocker · {volume.MountPoint}</span>
                      <b className={volume.ProtectionStatus === 'On' ? 'green' : 'red'}>
                        {volume.ProtectionStatus === 'On'
                          ? `ON${volume.EncryptionPercentage === 100
                            ? ''
                            : ` ${volume.EncryptionPercentage ?? 0}%`}`
                          : (volume.ProtectionStatus || 'OFF').toUpperCase()}
                      </b>
                    </div>
                  ))
                ) : (
                  <div className="sec-row">
                    <span>BitLocker</span>
                    <b className="muted">NO VOLUMES</b>
                  </div>
                )
              )}

              {rdp && (
                <div className="sec-row">
                  <span>Remote Desktop (RDP)</span>
                  <b className={rdp.enabled == null ? 'muted' : rdp.enabled ? 'red' : 'green'}>
                    {rdp.enabled == null
                      ? 'UNKNOWN'
                      : rdp.enabled
                        ? `ON${rdp.port ? ` :${rdp.port}` : ''}`
                        : 'OFF'}
                  </b>
                </div>
              )}

              {shares && (
                !shares.ok ? (
                  <div className="sec-row" title={shares.error || ''}>
                    <span>Network shares</span>
                    <b className="muted">UNAVAILABLE</b>
                  </div>
                ) : shares.items?.length > 0 ? shares.items.map(share => (
                  <div className="sec-row" key={share.Name} title={share.Path || ''}>
                    <span>Network share · {share.Name}</span>
                    <b className="amber">OPEN</b>
                  </div>
                )) : (
                  <div className="sec-row">
                    <span>Network shares</span>
                    <b className="green">NONE</b>
                  </div>
                )
              )}

              {admins && (
                !admins.ok ? (
                  <div className="sec-row" title={admins.error || ''}>
                    <span>Local administrators</span>
                    <b className="muted">UNAVAILABLE</b>
                  </div>
                ) : (
                  <>
                    <div className="sec-row">
                      <span>Built-in Administrator</span>
                      <b className={admins.builtin_administrator?.Enabled ? 'amber' : 'green'}>
                        {admins.builtin_administrator
                          ? (admins.builtin_administrator.Enabled ? 'ENABLED' : 'DISABLED')
                          : 'UNKNOWN'}
                      </b>
                    </div>
                    {admins.members?.map(member => (
                      <div className="sec-row" key={member.Name}>
                        <span>Admin · {member.Name}</span>
                        <b className="muted">{member.PrincipalSource || member.ObjectClass || 'ACCOUNT'}</b>
                      </div>
                    ))}
                  </>
                )
              )}

              {wifi && !wifi.ok && (
                <div className="sec-row" title={wifi.error || ''}>
                  <span>Wi-Fi</span>
                  <b className="muted">UNAVAILABLE</b>
                </div>
              )}

              {wifi?.ok && (
                <>
                  {wifi.interfaces?.length > 0 ? wifi.interfaces.map(iface => {
                    const connected = (iface.State || '').toLowerCase() === 'connected'

                    return (
                      <div className="sec-row" key={iface.Name || iface.SSID || 'wifi'}>
                        <span>
                          Wi-Fi · {iface.Name || 'adapter'}
                          {connected && iface.SSID ? ` (${iface.SSID})` : ''}
                        </span>
                        <b className={!connected ? 'muted' : weakWifi(iface) ? 'red' : 'green'}>
                          {!connected
                            ? (iface.State || 'DISCONNECTED').toUpperCase()
                            : `${iface.Authentication || 'UNKNOWN'}${iface.Cipher ? ` · ${iface.Cipher}` : ''}`}
                        </b>
                      </div>
                    )
                  }) : (
                    <div className="sec-row">
                      <span>Wi-Fi</span>
                      <b className="muted">NO ADAPTER</b>
                    </div>
                  )}
                  {wifi.gateways?.map(gateway => (
                    <div className="sec-row" key={gateway.Interface || gateway.IPv4Gateway}>
                      <span>Router gateway · {gateway.Interface || 'network'}</span>
                      <b className="muted">
                        {gateway.IPv4Gateway || gateway.IPv6Gateway || 'UNKNOWN'}
                        {gateway.DNS?.length > 0 ? ` · DNS ${gateway.DNS.join(', ')}` : ''}
                      </b>
                    </div>
                  ))}
                </>
              )}

              {router?.ok && router.gateways?.map(gateway => (
                <div className="sec-row" key={`router-${gateway.Address}`}>
                  <span>
                    Router admin · {gateway.Address}
                    {gateway.OpenPorts?.length > 0
                      ? ` (${gateway.Ports
                        .filter(port => port.Open)
                        .map(port => `${port.Port} ${port.Service}`)
                        .join(', ')})`
                      : ''}
                  </span>
                  <b className={gateway.OpenPorts?.includes(23)
                    ? 'red'
                    : gateway.OpenPorts?.includes(80)
                      ? 'amber'
                      : gateway.OpenPorts?.length > 0
                        ? 'green'
                        : 'muted'}>
                    {gateway.OpenPorts?.includes(23)
                      ? 'TELNET OPEN'
                      : gateway.OpenPorts?.length > 0
                        ? gateway.OpenPorts.join(', ')
                        : 'NONE OPEN'}
                  </b>
                </div>
              ))}

              {software?.ok && (
                <>
                  <div className="sec-row">
                    <span>Outdated software ({software.installed_count ?? 0} installed)</span>
                    <b className={software.outdated?.length > 0 ? 'amber' : 'green'}>
                      {software.outdated?.length > 0
                        ? `${software.outdated.length} FLAGGED`
                        : 'NONE'}
                    </b>
                  </div>
                  {(software.outdated || []).map(item => (
                    <div className="sec-row" key={`${item.Name}-${item.Version}`}>
                      <span>
                        {item.Name} <small className="muted">· {item.Version}</small>
                        <small className="muted"> · {item.Reason}</small>
                      </span>
                      <b className={item.Severity === 'medium' ? 'amber' : 'cyan'}>
                        {String(item.Severity || 'low').toUpperCase()}
                      </b>
                    </div>
                  ))}
                </>
              )}
            </div>
          )}
        </article>

        <article className="panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">THIS MACHINE</span>
              <h3>Listening ports</h3>
            </div>
            <span className="muted">{ports.length} PORTS</span>
          </div>

          {!scanned ? (
            <div className="sec-empty">{stale ? "Details from the last scan were not kept by the earlier version. Run a scan to refresh." : "Run a scan to list listening ports."}</div>
          ) : latest.ports.ok === false ? (
            <div className="sec-empty">{latest.ports.error}</div>
          ) : (
            <div className="proc-table">
              <div className="sec-grid sec-ports proc-head">
                <span>PORT</span>
                <span>PROCESS</span>
                <span>REACH</span>
              </div>
              {ports.map(item => (
                <div className="sec-grid sec-ports proc-row" key={item.port}>
                  <b>{item.port}</b>
                  <span title={item.process}>
                    {item.process}{item.service ? ` · ${item.service}` : ''}
                  </span>
                  <span className={item.exposed ? (item.service ? 'red' : 'amber') : 'green'}>
                    {item.exposed ? 'NETWORK' : 'LOCAL'}
                  </span>
                </div>
              ))}
            </div>
          )}
        </article>

        <article className="panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">YOUR NETWORK</span>
              <h3>Devices</h3>
            </div>
            <span className="muted">
              {devices.filter(device => device.present).length} ONLINE · {devices.length} SEEN
            </span>
          </div>

          {devices.length === 0 ? (
            <div className="sec-empty">
              No devices yet. The ARP table only lists hosts this PC recently talked to.
            </div>
          ) : (
            <div className="proc-table">
              <div className="sec-grid sec-devices proc-head">
                <span>IP</span>
                <span>DEVICE</span>
                <span>STATUS</span>
              </div>
              {devices.map(device => (
                <Fragment key={device.mac}>
                  <div className="sec-grid sec-devices proc-row">
                    <b>{device.ip}</b>
                    <span className="device-id" title={device.mac}>
                      <button
                        type="button"
                        className="link-btn device-name"
                        onClick={() => renameDevice(device)}
                      >
                        {device.label || device.hostname || 'Unknown device'}
                      </button>
                      <small className="device-meta">
                        {device.vendor || 'Vendor not in IEEE registry'} · {device.mac}
                        {!device.present && <span className="offline-tag">OFFLINE</span>}
                      </small>
                      {device.tags?.length > 0 && (
                        <span className="device-tags">
                          {device.tags.map(tag => (
                            <span className="device-tag" key={tag}>{tag}</span>
                          ))}
                        </span>
                      )}
                      {device.note && (
                        <small className="device-note-text">{device.note}</small>
                      )}
                    </span>
                    <span className="device-actions">
                      <button
                        type="button"
                        className={`ghost-btn ${device.trusted ? '' : 'danger'}`}
                        onClick={() => updateDevice(device.mac, { trusted: !device.trusted })}
                      >
                        {device.trusted ? 'TRUSTED' : 'UNTRUSTED'}
                      </button>
                      <button
                        type="button"
                        className="ghost-btn"
                        onClick={() =>
                          editingDevice === device.mac
                            ? cancelDeviceEdit()
                            : startDeviceEdit(device)}
                      >
                        <Pencil size={11} />
                        {editingDevice === device.mac ? 'CLOSE' : 'NOTE'}
                      </button>
                    </span>
                  </div>

                  {editingDevice === device.mac && (
                    <form
                      className="device-editor"
                      onSubmit={event => saveDeviceEdit(event, device)}
                    >
                      <label htmlFor={`device-note-${device.mac}`}>
                        NOTE
                        <textarea
                          id={`device-note-${device.mac}`}
                          rows={2}
                          maxLength={500}
                          value={deviceDraft.note}
                          placeholder="What is this device, and where is it?"
                          onChange={event =>
                            setDeviceDraft(current => ({
                              ...current,
                              note: event.target.value
                            }))}
                        />
                      </label>
                      <label htmlFor={`device-tags-${device.mac}`}>
                        TAGS
                        <input
                          id={`device-tags-${device.mac}`}
                          type="text"
                          maxLength={200}
                          value={deviceDraft.tags}
                          placeholder="work, office, trusted"
                          onChange={event =>
                            setDeviceDraft(current => ({
                              ...current,
                              tags: event.target.value
                            }))}
                        />
                      </label>
                      <div className="device-editor-actions">
                        <button type="submit" className="primary-btn">
                          SAVE DEVICE
                        </button>
                        <button
                          type="button"
                          className="ghost-btn"
                          onClick={cancelDeviceEdit}
                        >
                          CANCEL
                        </button>
                        {deviceError && <small className="red">{deviceError}</small>}
                      </div>
                    </form>
                  )}
                </Fragment>
              ))}
            </div>
          )}

          <p className="device-note muted">
            Names come from reverse DNS and NetBIOS; vendors from the public IEEE
            registry. Click a name to relabel a device, or NOTE to add a description
            and tags. Notes and tags survive rescans and restarts.
          </p>
        </article>
      </div>

      <article className="panel">
        <div className="panel-head">
          <div>
            <span className="eyebrow">AUTHORIZED SCAN</span>
            <h3>Network port scan</h3>
          </div>
          <span className="muted">PRIVATE RANGES ONLY · MAX /24</span>
        </div>

        <form className="sec-scan-form" onSubmit={runPortScan}>
          <input
            type="text"
            value={target}
            onChange={event => setTarget(event.target.value)}
            placeholder="192.168.1.0/24 or 192.168.1.10"
            spellCheck="false"
          />
          <button
            type="submit"
            className="ghost-btn"
            disabled={portScanning || !authorized || !target.trim()}
          >
            <Radar size={12} className={portScanning ? 'spin' : ''} />
            {portScanning ? ' SCANNING...' : ' SCAN'}
          </button>
        </form>

        <label className="authorize">
          <input
            type="checkbox"
            checked={authorized}
            onChange={event => setAuthorized(event.target.checked)}
          />
          <span>
            <b>I own this network or am authorized to scan it</b>
            <small>
              Checks a fixed list of 27 common TCP ports. Public addresses and hostnames are rejected.
              Every scan is logged below.
            </small>
          </span>
        </label>

        {portError && (
          <div className="health-banner red sec-gap">
            <TriangleAlert size={16} /> <span>{portError}</span>
          </div>
        )}

        {portScan && (
          <div className="sec-result">
            <p className="muted">
              <Network size={12} /> {portScan.summary}
            </p>
            {portScan.hosts.length === 0 ? (
              <div className="sec-empty">No open ports found on the checked list.</div>
            ) : (
              <div className="sec-rows">
                {portScan.hosts.map(host => (
                  <div className="sec-row" key={host.host}>
                    <b>{host.host}</b>
                    <span className="sec-chips">
                      {host.ports.map(port => (
                        <em key={port.port} className={port.risky ? 'risky' : ''}>
                          {port.port}{port.service ? ` ${port.service}` : ''}
                        </em>
                      ))}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </article>

      {overview?.last_scan && (
        <article className="panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">CHANGES SINCE LAST SCAN</span>
              <h3>Scan diff</h3>
            </div>
            <span className="muted">
              {formatWhen(overview.last_scan.finished_at || overview.last_scan.started_at)}
            </span>
          </div>

          {diff?.changed ? (
            <div className="sec-rows">
              {(diff.new_devices || []).map(device => (
                <div className="sec-row" key={`dev-${device.mac}`}>
                  <span>
                    New device on network · {device.name || device.ip}
                    <small className="muted"> · {device.vendor || device.mac}</small>
                  </span>
                  <span className="amber">{device.ip || '—'}</span>
                </div>
              ))}

              {(diff.new_ports || []).length > 0 && (
                <div className="sec-row">
                  <span>New listening port(s)</span>
                  <span className="amber">{diff.new_ports.join(', ')}</span>
                </div>
              )}

              {(diff.new_autoruns || []).map(item => (
                <div className="sec-row" key={`auto-${item.fingerprint || item.name}`}>
                  <span>
                    New startup entry · {item.name}
                    <small className="muted"> · {item.location}</small>
                  </span>
                  <span className="amber">NEW</span>
                </div>
              ))}

              {(diff.returned_devices || []).length > 0 && (
                <div className="sec-row">
                  <span>Trusted device back online</span>
                  <span className="green">
                    {diff.returned_devices.map(item => item.name || item.mac).join(', ')}
                  </span>
                </div>
              )}

              {(diff.ip_changes || []).map(item => (
                <div className="sec-row" key={`ip-${item.mac}`}>
                  <span>IP address changed · {item.name || item.mac}</span>
                  <span className="amber">{item.previous_ip} → {item.ip}</span>
                </div>
              ))}

              {(diff.went_offline || []).length > 0 && (
                <div className="sec-row">
                  <span>Device(s) no longer present</span>
                  <span className="muted">{diff.went_offline.length}</span>
                </div>
              )}
            </div>
          ) : (
            <div className="sec-empty">
              <CircleCheck size={12} /> No changes since the previous scan.
            </div>
          )}
        </article>
      )}

      <article className="panel">
        <div className="panel-head">
          <div>
            <span className="eyebrow">AUDIT TRAIL</span>
            <h3>Scan log</h3>
          </div>
          <span className="muted">LAST {runs.length}</span>
        </div>

        {runs.length === 0 ? (
          <div className="sec-empty">No scans recorded.</div>
        ) : (
          <div className="sec-rows">
            {runs.map(run => (
              <div className="sec-row" key={run.id}>
                <span>
                  {run.kind === 'quick_scan' ? 'Quick scan' : 'Port scan'}
                  {run.target && run.kind === 'port_scan' ? ` · ${run.target}` : ''}
                  <small className="muted"> · {formatWhen(run.started_at)}</small>
                </span>
                <span className={run.status === 'ok' ? 'green' : 'red'} title={run.error || run.summary || ''}>
                  {run.status.toUpperCase()}{run.error ? ` · ${run.error}` : ''}
                </span>
              </div>
            ))}
          </div>
        )}
      </article>

      <div className="monitor-foot">
        <ShieldCheck size={13} />
        Defensive and read-only · only your own devices and network · nothing leaves localhost
      </div>
    </section>
  )
}
