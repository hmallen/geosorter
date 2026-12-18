import type { ClipExport } from '../useClipExport'
import { formatMarkerTime } from '../videoMarkers'

export default function ClipStatus({ manager, embedded = false }: { manager: ClipExport; embedded?: boolean }) {
  const { job, busy, offline, running, error, clear, cancel, download } = manager
  return <section className={embedded ? 'clip-status' : 'clip-status clip-toast'} aria-label="Clip export status">
    <div role="status">
      {running && <>
        <strong>{job?.phase || 'Checking export'} · {Math.floor((job?.progress ?? 0) * 100)}%</strong>
        <progress max={1} value={job?.progress ?? 0} aria-label="Clip progress" />
        {embedded && <p>You can close the viewer and keep browsing. Wait for the export to finish before moving files.</p>}
      </>}
      {job?.state === 'done' && <>
        <strong>Clip ready · {formatMarkerTime(job.duration_s)} · {(job.size / 1024 ** 2).toFixed(1)} MB</strong>
        {job.expires_at && <p>Download before {new Date(job.expires_at * 1000).toLocaleTimeString()} or before quitting GeoSorter.</p>}
      </>}
      {job?.state === 'error' && <p role="alert">{job.error || 'Export failed. Please retry.'}</p>}
      {job?.state === 'cancelled' && <strong>Export cancelled</strong>}
      {job?.state === 'expired' && <p>Clip expired or unavailable. Export it again.</p>}
      {offline && <p>Reconnecting to GeoSorter…</p>}
      {error && <p role="alert">{error}</p>}
    </div>
    <div className="clip-buttons">
      {running && <button disabled={busy} onClick={() => void cancel()}>Cancel export</button>}
      {job?.state === 'done' && <button className="clip-primary" disabled={busy} onClick={() => void download()}>
        {busy ? 'Downloading…' : 'Download MP4'}
      </button>}
      {(!running || offline) && <button disabled={busy} onClick={clear}>
        {embedded ? job?.state === 'done' ? 'New clip' : 'Back to editor' : 'Dismiss'}
      </button>}
    </div>
  </section>
}
