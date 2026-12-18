import { formatMarkerTime, parseMarkerTime, type VideoMarker } from './videoMarkers'

export interface ClipSource {
  file_id: number
  companion_id: number | null
  filename: string
  gap_s: number | null
  sequence_jump?: boolean
  error?: string
  path?: string
  version?: string
  duration_s?: number
  width?: number
  height?: number
  rate?: string
  audio?: boolean
  audio_error?: string | null
  markers?: Pick<VideoMarker, 'id' | 'time_s' | 'note'>[]
}

export interface ClipSources {
  sources: ClipSource[]
  max_parts: number
  max_seconds: number
  first: number
  total: number
}

export interface CutPoint { index: number; time: string }
export interface Selection { start: CutPoint; end: CutPoint }
export interface PreviewPart { index: number; start: number; end: number }

export interface ClipRequest {
  ranges: {
    file_id: number
    companion_id: number | null
    version: string
    start_s: number
    end_s: number
  }[]
  include_audio: boolean
  confirm_join: boolean
}

export interface ClipJob {
  job_id: string
  state: 'pending' | 'running' | 'done' | 'error' | 'cancelled' | 'expired'
  duration_s: number
  phase: string
  progress: number
  size: number
  expires_at: number | null
  error: string | null
}

export function initialSelection(index: number, duration: number, time: number): Selection {
  const center = Math.min(duration, Math.max(0, time))
  return {
    start: { index, time: formatMarkerTime(Math.max(0, center - 5)) },
    end: { index, time: formatMarkerTime(Math.min(duration, center + 5)) },
  }
}

export function joinLabel(source: ClipSource): string {
  if (source.sequence_jump) return 'Nonconsecutive file numbers · timing unknown'
  if (source.gap_s === null) return 'Split file · timing unknown'
  if (source.gap_s === 0) return 'No time gap'
  return `${Math.abs(source.gap_s)} s ${source.gap_s > 0 ? 'gap' : 'overlap'}`
}

// The out point is exclusive. The preview and the request both use the
// nearest source frame, including on a fractional (e.g. 30000/1001) time base.
export function frameTime(time: number, source: ClipSource): number {
  const [num, den = 1] = source.rate!.split('/').map(Number)
  return Math.round(time * num / den) * den / num
}

export function planSelection(catalog: ClipSources, selection: Selection, audio: boolean) {
  const { sources, max_parts, max_seconds } = catalog
  const { start, end } = selection
  const from = parseMarkerTime(start.time)
  const to = parseMarkerTime(end.time)
  if (from === null || to === null) return 'Enter seconds, MM:SS or HH:MM:SS.'
  if (end.index < start.index || (start.index === end.index && to <= from)) {
    return 'Set the out point after the in point.'
  }
  if (end.index - start.index >= max_parts) return `Select at most ${max_parts} recordings.`
  const first = sources[start.index]
  const parts: PreviewPart[] = []
  const ranges: ClipRequest['ranges'] = []
  let duration = 0
  for (let index = start.index; index <= end.index; index++) {
    const src = sources[index]
    if (!src || src.error || !src.duration_s || !src.version || !src.rate) {
      return src?.error ?? 'Select an available original recording.'
    }
    if (src.width !== first.width || src.height !== first.height || src.rate !== first.rate) {
      return 'Choose recordings with matching resolution and frame rate.'
    }
    if (audio && src.audio_error) return src.audio_error
    const a = index === start.index ? from : 0
    const b = index === end.index ? to : src.duration_s
    if (a >= src.duration_s || b > src.duration_s + 0.00051) {
      return `Choose a time within ${src.filename} (up to ${formatMarkerTime(src.duration_s)}).`
    }
    const start_s = frameTime(a, src)
    const end_s = frameTime(b, src)
    if (end_s <= start_s) return 'Include at least one frame from each selected recording.'
    parts.push({ index, start: start_s, end: end_s })
    ranges.push({ file_id: src.file_id, companion_id: src.companion_id, version: src.version, start_s, end_s })
    duration += end_s - start_s
  }
  if (duration > max_seconds + 0.001) return `Choose a clip of ${max_seconds / 60} minutes or less.`
  return { parts, ranges, duration }
}

export function joinPreview(parts: PreviewPart[], position: number): PreviewPart[] {
  const before = parts[position - 1]
  const after = parts[position]
  return [
    { ...before, start: Math.max(before.start, before.end - 2) },
    { ...after, end: Math.min(after.end, after.start + 2) },
  ]
}

const base = '/api/clip-export'

async function checked(resp: Response): Promise<Response> {
  if (!resp.ok) {
    const { detail } = await resp.json().catch(() => ({}))
    const message = typeof detail === 'string' ? detail : detail?.message
    throw new Error(message || `Clip request failed (${resp.status}). Please retry.`)
  }
  return resp
}

export async function getClipSources(fetchFn: typeof fetch, fileId: number, signal: AbortSignal,
  companionId: number | null = null): Promise<ClipSources> {
  const part = companionId === null ? '' : `?companion_id=${companionId}`
  return (await checked(await fetchFn(`${base}/sources/${fileId}${part}`, { signal }))).json()
}

export async function startClip(fetchFn: typeof fetch, request: ClipRequest): Promise<string> {
  const resp = await checked(await fetchFn(base, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request),
  }))
  return (await resp.json()).job_id
}

export async function getClipJob(fetchFn: typeof fetch, id: string, signal: AbortSignal): Promise<ClipJob | null> {
  const resp = await fetchFn(`${base}/status/${encodeURIComponent(id)}`, { signal })
  if (resp.status === 404 || resp.status === 410) return null
  return (await checked(resp)).json()
}

export async function cancelClip(fetchFn: typeof fetch, id: string) {
  await checked(await fetchFn(`${base}/cancel/${encodeURIComponent(id)}`, { method: 'POST' }))
}

// Keep bearer tokens out of URLs. For large clips, stream directly to a file
// when the browser supports it. Smaller downloads use the ordinary download UI.
export async function downloadClip(fetchFn: typeof fetch, job: ClipJob) {
  type Picker = (options: { suggestedName: string }) => Promise<FileSystemFileHandle>
  const picker = (window as Window & { showSaveFilePicker?: Picker }).showSaveFilePicker
  const handle = job.size > 256 * 1024 * 1024 && picker
    ? await picker.call(window, { suggestedName: 'clip.mp4' }) : null
  const resp = await checked(await fetchFn(`${base}/download/${encodeURIComponent(job.job_id)}`))
  if (!resp.body || resp.headers.get('Content-Type') !== 'video/mp4') {
    await resp.body?.cancel()
    throw new Error('Clip unavailable. Export it again.')
  }
  if (handle) {
    try {
      await resp.body.pipeTo(await handle.createWritable())
    } catch (error) {
      // A denied file handle can fail before pipeTo takes ownership.
      // Let the server release its pin on the temporary file immediately.
      await resp.body.cancel().catch(() => {})
      throw error
    }
    return
  }
  const url = URL.createObjectURL(await resp.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = 'clip.mp4'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
}
