import { useEffect, useRef, useState } from 'react'
import { cancelClip, downloadClip, getClipJob, startClip, type ClipJob, type ClipRequest } from './clipExport'
import { useAuthContext } from './useAuth'

const storageKey = 'geosorter.clipJob'

function remember(id: string | null) {
  try {
    if (id) sessionStorage.setItem(storageKey, id)
    else sessionStorage.removeItem(storageKey)
  } catch { /* Private mode may disallow storage. */ }
}

// The editor and viewer may both close while encoding. Keep a single monitor
// above them and reattach on a page reload without repeating the POST.
export function useClipExport() {
  const { isAdmin, authFetch } = useAuthContext()
  const [id, setId] = useState<string | null>(() => {
    try { return sessionStorage.getItem(storageKey) } catch { return null }
  })
  const [job, setJob] = useState<ClipJob | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [offline, setOffline] = useState(false)
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)

  useEffect(() => {
    if (!id || !isAdmin) return
    const controller = new AbortController()
    const { signal } = controller
    let timer: ReturnType<typeof setTimeout>
    async function poll(jobId: string) {
      try {
        const value = await getClipJob(authFetch, jobId, signal)
        if (signal.aborted) return
        setOffline(false)
        if (!value) {
          remember(null)
          setJob({ job_id: jobId, state: 'expired', duration_s: 0, phase: '', progress: 0, size: 0,
            expires_at: null, error: null })
          return
        }
        setJob(value)
        if (value.state === 'running' || value.state === 'pending') {
          timer = setTimeout(() => void poll(jobId), 600)
        } else if (value.state === 'done' && value.expires_at) {
          timer = setTimeout(() => void poll(jobId), Math.max(1000, value.expires_at * 1000 - Date.now() + 100))
        } else remember(null)
      } catch {
        if (signal.aborted) return
        setOffline(true)
        timer = setTimeout(() => void poll(jobId), 3000)
      }
    }
    void poll(id)
    return () => { controller.abort(); clearTimeout(timer) }
  }, [id, isAdmin, authFetch])

  async function perform(action: () => Promise<void>) {
    if (pending.current) return
    pending.current = true
    setBusy(true)
    setError(null)
    try { await action() }
    catch (e) {
      if (!(e instanceof DOMException && e.name === 'AbortError')) {
        setError(e instanceof Error ? e.message : 'Please retry the export.')
      }
    } finally {
      pending.current = false
      setBusy(false)
    }
  }

  function clear() {
    remember(null)
    setId(null)
    setJob(null)
    setOffline(false)
    setError(null)
  }

  const running = !!id && (!job || job.state === 'pending' || job.state === 'running')
  return {
    id, job, busy, error, offline, running, clear,
    start: (request: ClipRequest) => perform(async () => {
      const next = await startClip(authFetch, request)
      remember(next)
      setJob(null)
      setId(next)
    }),
    cancel: () => id && perform(() => cancelClip(authFetch, id)),
    download: () => job && perform(() => downloadClip(authFetch, job)),
  }
}

export type ClipExport = ReturnType<typeof useClipExport>
