import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { videoUrl } from '../api'
import {
  frameTime, getClipSources, initialSelection, joinLabel, joinPreview, planSelection,
  type ClipSource, type ClipSources, type CutPoint, type PreviewPart, type Selection,
} from '../clipExport'
import { useAuthContext } from '../useAuth'
import type { ClipExport } from '../useClipExport'
import { formatMarkerTime, parseMarkerTime } from '../videoMarkers'
import ClipStatus from './ClipStatus'
import './ClipEditor.css'

interface Props {
  fileId: number
  path: string
  time: number
  title: string
  manager: ClipExport
  onClose: () => void
}

export default function ClipEditor({ fileId, path, time, title, manager, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { authFetch } = useAuthContext()
  const [anchor, setAnchor] = useState<Pick<ClipSource, 'file_id' | 'companion_id' | 'path' | 'version'>>({
    file_id: fileId, companion_id: null, path,
  })
  const [catalog, setCatalog] = useState<ClipSources | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  useLayoutEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])
  useEffect(() => {
    // Starting a job and returning to the editor replace the focused button.
    if (document.activeElement === document.body) dialog.current?.focus()
  }, [manager.id, manager.job?.state])
  useEffect(() => {
    if (manager.id || catalog) return
    const controller = new AbortController()
    const { signal } = controller
    getClipSources(authFetch, anchor.file_id, signal, anchor.companion_id).then((data) => {
      if (signal.aborted) return
      const current = data.sources.find((s) => s.file_id === anchor.file_id && s.companion_id === anchor.companion_id)
      if (!current || (!current.error && anchor.path && current.path !== anchor.path) ||
          (anchor.version && current.version !== anchor.version)) {
        throw new Error('This recording moved. Reload the library and reopen it.')
      }
      setCatalog(data)
    }).catch((e) => { if (!signal.aborted) setError(String(e)) })
    return () => controller.abort()
  }, [anchor, authFetch, attempt, catalog, manager.id])
  const center = catalog?.sources.findIndex((s) =>
    s.file_id === anchor.file_id && s.companion_id === anchor.companion_id) ?? -1
  function close() {
    dialog.current?.close()
    onClose()
  }

  return <dialog className="clip-dialog" ref={dialog} aria-labelledby="clip-title"
    onKeyDown={(e) => e.stopPropagation()} onPointerDown={(e) => e.stopPropagation()}
    onClick={(e) => e.stopPropagation()} onCancel={(e) => { e.preventDefault(); close() }}>
    <header className="clip-header">
      <div><h2 id="clip-title">Export clip</h2><span>{title}</span></div>
      <button autoFocus aria-label="Close clip editor" onClick={close}>×</button>
    </header>
    {manager.id && <ClipStatus embedded manager={manager} />}
    {!manager.id && (error
      ? <p className="clip-message" role="alert">{error} <button onClick={() => { setError(null); setAttempt(attempt + 1) }}>Retry</button></p>
      : !catalog && <p className="clip-message" role="status">Checking original recordings…</p>)}
    {catalog && manager.job?.state !== 'done' && <CutEditor catalog={catalog} manager={manager}
      center={center} time={anchor.file_id === fileId && anchor.companion_id === null ? time : 0}
      onBrowse={(source) => { setCatalog(null); setAnchor(source) }} />}
  </dialog>
}

interface Cursor {
  index: number
  time: number
  loop?: PreviewPart[]
  position?: number
}

interface CutEditorProps {
  catalog: ClipSources
  manager: ClipExport
  center: number
  time: number
  onBrowse: (source: ClipSource) => void
}

function CutEditor({ catalog, manager, center, time, onBrowse }: CutEditorProps) {
  const { sources, first, total } = catalog
  const [selection, setSelection] = useState(() => initialSelection(center, sources[center].duration_s ?? 0, time))
  const [cursor, setCursor] = useState<Cursor>({ index: center, time })
  const [confirmed, setConfirmed] = useState(false)
  const [audio, setAudio] = useState(true)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [ready, setReady] = useState(false)
  const video = useRef<HTMLVideoElement>(null)
  const review = useRef<HTMLElement>(null)
  const current = sources[cursor.index]
  const plan = planSelection(catalog, selection, audio)
  const join = selection.start.index !== selection.end.index
  const reviewAction = typeof plan === 'string' ? 'Show issue' : join && !confirmed ? 'Review join' : null
  const markerOptions = sources.flatMap((source, index) =>
    (source.markers ?? []).map((marker) => ({ index, marker })))

  useEffect(() => {
    if (manager.error) review.current?.querySelector('[role=alert]')?.scrollIntoView({ block: 'nearest' })
  }, [manager.error])

  // Preview is intentionally separate from the viewer. It never changes the
  // selected marker, lightbox navigation, map position or normal autoplay.
  useEffect(() => {
    const el = video.current
    if (!el || manager.id) return
    const { loop, position = 0 } = cursor
    let frame = 0
    let active = true
    const advance = () => {
      if (!active || !loop) return
      active = false
      el.pause()
      const next = (position + 1) % loop.length
      if (loop[next].index !== cursor.index) setReady(false)
      setCursor({ index: loop[next].index, time: loop[next].start, loop, position: next })
    }
    const tick = () => {
      if (!active || !loop) return
      if (el.currentTime >= loop[position].end) advance()
      else frame = requestAnimationFrame(tick)
    }
    const seek = () => {
      if (!active) return
      el.currentTime = Math.min(cursor.time, el.duration)
      if (!loop) return
      void el.play().then(() => {
        if (active) frame = requestAnimationFrame(tick)
      }).catch(() => {
        if (active) setPreviewError('Preview could not play. Check the recording and retry.')
      })
    }
    if (el.readyState >= 1) seek()
    else el.addEventListener('loadedmetadata', seek, { once: true })
    el.addEventListener('ended', advance)
    return () => {
      active = false
      el.pause()
      cancelAnimationFrame(frame)
      el.removeEventListener('loadedmetadata', seek)
      el.removeEventListener('ended', advance)
    }
  }, [cursor, manager.id])

  function jump(index: number, time = 0, loop?: PreviewPart[]) {
    if (index !== cursor.index) setReady(false)
    setPreviewError(null)
    setCursor({ index, time, loop })
  }

  function preview(parts: PreviewPart[]) {
    jump(parts[0].index, parts[0].start, parts)
    video.current?.scrollIntoView({ block: 'nearest' })
  }

  function change(which: keyof Selection, point: CutPoint) {
    setSelection({ ...selection, [which]: point })
    setConfirmed(false)
    if (manager.error) manager.clear()
  }

  function endpoint(which: keyof Selection) {
    const start = which === 'start'
    const label = start ? 'In' : 'Out'
    const point = selection[which]
    const source = sources[point.index]
    function setPoint(index: number, seconds: number) {
      change(which, { index, time: formatMarkerTime(seconds) })
      jump(index, seconds)
    }
    function seekTypedTime() {
      const seconds = parseMarkerTime(point.time)
      if (seconds !== null && source.rate && source.duration_s && seconds <= source.duration_s + 0.00051) {
        jump(point.index, frameTime(seconds, source))
      }
    }
    return <fieldset className="clip-point">
      <legend>{label} point</legend>
      <select aria-label={`${label} recording`} value={point.index}
        onChange={(e) => {
          const index = Number(e.target.value)
          setPoint(index, start ? 0 : sources[index].duration_s ?? 0)
        }}>
        {sources.map((s, i) => <option value={i} key={i} disabled={!!s.error}>
          {first + i + 1} · {s.filename}
        </option>)}
      </select>
      <div className="clip-point-row">
        <input aria-label={`${label} time`} aria-describedby="clip-time-help" spellCheck={false}
          value={point.time} onChange={(e) => {
            if (cursor.loop) jump(cursor.index, video.current?.currentTime)
            change(which, { ...point, time: e.target.value })
          }}
          onKeyDown={(e) => { if (e.key === 'Enter') seekTypedTime() }}
          onBlur={(e) => { if (!e.relatedTarget?.closest('button')) seekTypedTime() }} />
        <button disabled={!ready || !!current.error} title="Use the preview playhead"
          onClick={() => setPoint(cursor.index, video.current!.currentTime)}>Set {label.toLowerCase()}</button>
      </div>
      {markerOptions.length > 0 && <select aria-label={`Use marker as ${label.toLowerCase()} point`} value=""
        onChange={(e) => {
          const { index, marker } = markerOptions[Number(e.target.value)]
          setPoint(index, marker.time_s)
        }}>
        <option value="" disabled>Use marker…</option>
        {markerOptions.map(({ index, marker }, i) => <option key={i} value={i}>
          {first + index + 1} · {formatMarkerTime(marker.time_s)} · {marker.note.slice(0, 100) || sources[index].filename}
        </option>)}
      </select>}
      {source.duration_s && <small>Ends at {formatMarkerTime(source.duration_s)}</small>}
    </fieldset>
  }

  if (manager.id) return null
  return <>
    <div className="clip-workspace">
      <div className="clip-stage">
        <label className="clip-recording">Preview recording
          <select value={cursor.index} onChange={(e) => jump(Number(e.target.value))}>
            {sources.map((source, i) => <option value={i} key={i}>{first + i + 1} · {source.filename}</option>)}
          </select>
        </label>
        {current.path ? <video ref={video} key={current.path} src={videoUrl(current.path)} preload="auto"
          controls={!cursor.loop} playsInline muted={!audio} aria-label="Clip preview"
          onLoadedMetadata={() => setReady(true)}
          onError={() => { setReady(false); setPreviewError('The browser could not load this preview.') }} />
          : <p role="alert">{current.error}</p>}
        <div className="clip-buttons">
          {cursor.loop
            ? <button onClick={() => jump(cursor.index, video.current?.currentTime)}>Stop preview</button>
            : <button disabled={typeof plan === 'string'} onClick={() => typeof plan !== 'string' && preview(plan.parts)}>Loop preview</button>}
          <span>{first + cursor.index + 1} of {total}{current.width && ` · ${current.width} × ${current.height}`}</span>
        </div>
        {previewError && <p role="alert">{previewError}</p>}
        {total > sources.length && <div className="clip-buttons">
          <small>Start a new selection</small>
          {first > 0 && <button onClick={() => onBrowse(sources[0])}>Earlier recordings</button>}
          {first + sources.length < total &&
            <button onClick={() => onBrowse(sources[sources.length - 1])}>Later recordings</button>}
        </div>}
        <div className="clip-endpoints">{endpoint('start')}{endpoint('end')}</div>
        <small id="clip-time-help">Enter seconds or MM:SS.sss and press Enter to seek. Cuts snap to the nearest frame.</small>
      </div>
      <section className="clip-review" aria-label="Selected recordings" ref={review} tabIndex={-1}>
        <h3>Clip sequence</h3>
        {typeof plan === 'string' ? <p role="alert">{plan}</p> : <>
          <ol>{plan.parts.map((part, position) => {
            const source = sources[part.index]
            return <li key={part.index}>
              {position > 0 && <div className="clip-join">
                <span>{joinLabel(source)}</span>
                <button onClick={() => preview(joinPreview(plan.parts, position))}>Preview join</button>
              </div>}
              <button className="clip-source" aria-current={part.index === cursor.index}
                onClick={() => jump(part.index, part.start)}>
                <strong>{first + part.index + 1} · {source.filename}</strong>
                <span>{formatMarkerTime(part.start)} – {formatMarkerTime(part.end)}</span>
              </button>
            </li>
          })}</ol>
          {join && <>
            <p>Timing is inferred. Gaps are skipped and overlapping footage is kept from both recordings.</p>
            <label><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
              Join these recordings in this order</label>
          </>}
        </>}
        {sources.some((s) => s.audio) && <label>
          <input type="checkbox" checked={audio} onChange={(e) => { setAudio(e.target.checked); setConfirmed(false) }} />
          Include audio where available
        </label>}
        <p className="clip-privacy">The MP4 omits GPS tags, telemetry and marker notes. The picture and sound may still reveal the location.</p>
        {manager.error && <p role="alert">{manager.error}</p>}
      </section>
    </div>
    <footer className="clip-footer">
      <div>
        <strong>{typeof plan === 'string' ? 'Check cut points' : formatMarkerTime(plan.duration)}</strong>
        <small>MP4 · H.264{audio && typeof plan !== 'string' && plan.parts.some((p) => sources[p.index].audio) ? ' + AAC' : ''}</small>
      </div>
      {reviewAction &&
        <button className="clip-review-jump" onClick={() => {
          review.current?.focus({ preventScroll: true })
          review.current?.scrollIntoView({ block: 'start' })
        }}>{reviewAction} ↓</button>}
      <button className="clip-primary" disabled={manager.busy || typeof plan === 'string' || (join && !confirmed)}
        onClick={() => {
          if (typeof plan === 'string') return
          jump(cursor.index, video.current?.currentTime)
          void manager.start({ ranges: plan.ranges, confirm_join: join && confirmed, include_audio: audio })
        }}>{manager.busy ? 'Starting…' : 'Export MP4'}</button>
    </footer>
  </>
}
