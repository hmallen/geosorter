import { useId, useLayoutEffect, useRef, useState } from 'react'
import { formatMarkerTime, type VideoMarker } from '../videoMarkers'

interface Props {
  filename: string
  marker: VideoMarker
  onDelete: (id: number) => Promise<void>
}

// A modal keeps the jump target and scroll position in place, even on a phone.
// Both the global browser and the player use the same confirmation.
export default function MarkerDelete({ filename, marker, onDelete }: Props) {
  const id = useId()
  const dialog = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const pending = useRef(false)
  const [confirming, setConfirming] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const time = formatMarkerTime(marker.time_s)

  // A long marker list only needs one mounted dialog and one copy of its note.
  useLayoutEffect(() => {
    const el = dialog.current
    if (!el) return
    el.showModal()
    return () => el.close()
  }, [confirming])
  useLayoutEffect(() => {
    if (error && !confirming) trigger.current?.focus({ preventScroll: true })
  }, [error, confirming])

  function cancel() {
    if (pending.current) return
    dialog.current?.close()
    setConfirming(false)
    trigger.current?.focus({ preventScroll: true })
  }

  async function remove() {
    if (pending.current) return
    pending.current = true
    setDeleting(true)
    setError(null)
    const list = trigger.current?.closest('.markers-panel, .video-controls')
    const targets = Array.from(list?.querySelectorAll<HTMLButtonElement>('.marker-delete') ?? [])
    const index = targets.findIndex((button) => button === trigger.current)
    const next = targets[index + 1] ?? targets[index - 1] ??
      list?.querySelector<HTMLElement>('.location-search, [aria-controls="player-markers"]')
    try {
      await onDelete(marker.id)
      dialog.current?.close()
      next?.focus({ preventScroll: true })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not delete this marker. Please retry.')
    } finally {
      pending.current = false
      setDeleting(false)
      setConfirming(false)
    }
  }

  return <>
    <button ref={trigger} className="marker-delete" aria-label={`Delete marker at ${time} in ${filename}`}
      onClick={() => setConfirming(true)} disabled={deleting}>Delete</button>
    {confirming && <dialog ref={dialog} className="marker-dialog marker-delete-dialog" aria-labelledby={id}
      onCancel={(e) => { e.preventDefault(); cancel() }}
      onKeyDown={(e) => e.stopPropagation()} onPointerDown={(e) => e.stopPropagation()}>
      <h2 id={id}>Delete shared marker?</h2>
      <strong>{filename} · {time}</strong>
      <p className="marker-delete-note">{marker.note || 'Untitled marker'}</p>
      <p>This removes the marker from all identical copies of the video. The videos stay in your library.</p>
      <div className="marker-dialog-actions">
        <button autoFocus disabled={deleting} onClick={cancel}>Cancel</button>
        <button className="marker-confirm" disabled={deleting} onClick={() => void remove()}>
          {deleting ? 'Deleting…' : 'Confirm delete'}
        </button>
      </div>
    </dialog>}
    {error && <span role="alert" className="marker-delete-error">{error}</span>}
  </>
}
