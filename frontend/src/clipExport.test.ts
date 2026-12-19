import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  cancelClip, downloadClip, getClipJob, getClipSources, initialSelection, joinLabel, joinPreview,
  planSelection, startClip, type ClipJob, type ClipSource, type ClipSources,
} from './clipExport'

function source(id: number, over: Partial<ClipSource> = {}): ClipSource {
  return {
    file_id: id, companion_id: null, path: `Denver/${id}.MOV`, filename: `${id}.MOV`,
    version: String(id).repeat(32), gap_s: 0, duration_s: 6, width: 640, height: 360,
    rate: '24', audio: true, markers: [{ id, time_s: 3, note: 'Location' }], ...over,
  }
}

const catalog: ClipSources = {
  sources: [source(1), source(2, { gap_s: 1 }), source(2, { companion_id: 4, gap_s: null })],
  max_parts: 16, max_seconds: 1800, first: 0, total: 3,
}
const selection = { start: { index: 0, time: '4.875' }, end: { index: 1, time: '0:02.375' } }

describe('large downloads', () => {
  afterEach(() => vi.unstubAllGlobals())
  const job: ClipJob = {
    job_id: 'abc', duration_s: 10, state: 'done', phase: 'Ready', expires_at: null,
    size: 512 * 1024 ** 2, error: null, progress: 1,
  }
  const headers = { 'Content-Type': 'video/mp4' }

  it('streams to the chosen file without passing a token in the URL or building a blob', async () => {
    const write = vi.fn()
    const close = vi.fn()
    const response = new Response(new Uint8Array([5, 6, 7]), { headers })
    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(response)
    const picker = vi.fn().mockResolvedValue({ createWritable: async () => new WritableStream({ write, close }) })
    vi.stubGlobal('window', { showSaveFilePicker: picker })
    await downloadClip(fetchFn, job)
    expect(picker).toHaveBeenCalledWith({ suggestedName: 'clip.mp4' })
    expect(fetchFn).toHaveBeenCalledWith('/api/clip-export/download/abc')
    expect(write.mock.calls[0][0]).toEqual(new Uint8Array([5, 6, 7]))
    expect(close).toHaveBeenCalledOnce()
  })

  it('releases the response when the chosen location refuses a write', async () => {
    const cancel = vi.fn()
    const response = new Response(new ReadableStream({ cancel }), { headers })
    const createWritable = vi.fn().mockRejectedValue(new Error('access denied'))
    vi.stubGlobal('window', { showSaveFilePicker: async () => ({ createWritable }) })
    await expect(downloadClip(async () => response, job)).rejects.toThrow('access denied')
    expect(cancel).toHaveBeenCalledOnce()
  })
})

describe('selection to recording ranges', () => {
  it('starts around the playhead without silently joining recordings', () => {
    expect(initialSelection(1, 6, 2.375)).toEqual({
      start: { index: 1, time: '0:00.000' }, end: { index: 1, time: '0:06.000' },
    })
    expect(initialSelection(0, 3600, 3599).end.time).toBe('1:00:00.000')
  })

  it('cuts at two markers, omitting gaps, paths, filenames, notes and GPS', () => {
    const plan = planSelection(catalog, selection, true)
    if (typeof plan === 'string') throw new Error(plan)
    expect(plan.duration).toBe(3.5)
    expect(plan.ranges).toEqual([
      { file_id: 1, companion_id: null, version: '1'.repeat(32), start_s: 4.875, end_s: 6 },
      { file_id: 2, companion_id: null, version: '2'.repeat(32), start_s: 0, end_s: 2.375 },
    ])
    expect(joinPreview(plan.parts, 1)).toEqual([
      { index: 0, start: 4.875, end: 6 }, { index: 1, start: 0, end: 2 },
    ])
  })

  it('keeps all middle recordings and supports an indexed continuation as the out file', () => {
    const plan = planSelection(catalog, { ...selection, end: { index: 2, time: '2.374' } }, false)
    if (typeof plan === 'string') throw new Error(plan)
    expect(plan.duration).toBe(9.5)
    expect(plan.ranges[1]).toMatchObject({ start_s: 0, end_s: 6, companion_id: null })
    expect(plan.ranges[2]).toMatchObject({ file_id: 2, companion_id: 4, end_s: 2.375 })
  })

  it('aligns fractional frame rates to the nearest frame', () => {
    const plan = planSelection({ ...catalog, sources: [source(1, { rate: '30000/1001', duration_s: 6.006 })] },
      { start: { index: 0, time: '0:01.001' }, end: { index: 0, time: '5.00' } }, false)
    if (typeof plan === 'string') throw new Error(plan)
    expect(plan.duration).toBeCloseTo(4.004)
    expect(plan.ranges[0].end_s).toBe(5.005)
  })

  it.each([
    ['1', '1', 0], ['1:60', '3', 0], ['1', '0', 1], ['1', '7', 1], ['6', '4', 1],
    ['2', '2.001', 0], ['NaN', '5', 1], ['1', '5', -1],
  ] as const)('rejects empty or invalid intervals %s to %s on recording %s', (a, b, index) => {
    expect(typeof planSelection(catalog, { start: { index: 0, time: a }, end: { index, time: b } }, true))
      .toBe('string')
  })

  it('surfaces format and size problems before a job can be submitted', () => {
    const plan = (over: Partial<ClipSource>, audio = true) =>
      planSelection({ ...catalog, sources: [source(1), source(2, over)] }, selection, audio)
    expect(plan({ width: 800 })).toMatch(/resolution/)
    expect(plan({ rate: '30' })).toMatch(/frame rate/)
    expect(plan({ error: 'HDR unsupported' })).toMatch(/HDR/)
    expect(plan({ audio_error: 'Unsupported sound' })).toMatch(/sound/)
    expect(plan({ audio_error: 'Unsupported sound' }, false)).toHaveProperty('ranges')
    expect(planSelection({ ...catalog, max_parts: 1 }, selection, true)).toMatch(/at most/)
    expect(planSelection({ ...catalog, max_seconds: 3 }, selection, true)).toMatch(/minutes/)
  })

  it('distinguishes gaps, overlaps, adjacent recordings and unknown intervals', () => {
    expect(joinLabel(source(1))).toBe('No time gap')
    expect(joinLabel(source(2, { gap_s: -0.5 }))).toBe('0.5 s overlap')
    expect(joinLabel(catalog.sources[1])).toBe('1 s gap')
    expect(joinLabel(catalog.sources[2])).toContain('timing unknown')
    expect(joinLabel(source(2, { sequence_jump: true }))).toContain('Nonconsecutive')
  })
})

it('uses authenticated requests for discovery, start, polling and cancellation and reports stale jobs', async () => {
  const fetchFn = vi.fn<typeof fetch>()
  const signal = new AbortController().signal
  fetchFn.mockResolvedValueOnce(Response.json(catalog))
  await expect(getClipSources(fetchFn, 2, signal)).resolves.toEqual(catalog)
  expect(fetchFn).toHaveBeenLastCalledWith('/api/clip-export/sources/2', { signal })
  fetchFn.mockResolvedValueOnce(Response.json(catalog))
  await getClipSources(fetchFn, 2, signal, 15)
  expect(fetchFn).toHaveBeenLastCalledWith('/api/clip-export/sources/2?companion_id=15', { signal })
  const plan = planSelection(catalog, selection, false)
  if (typeof plan === 'string') throw new Error(plan)
  const body = { ranges: plan.ranges, include_audio: false, confirm_join: true }
  fetchFn.mockResolvedValueOnce(Response.json({ job_id: 'test' }))
  await expect(startClip(fetchFn, body)).resolves.toBe('test')
  expect(fetchFn).toHaveBeenLastCalledWith('/api/clip-export', expect.objectContaining({ method: 'POST', body: JSON.stringify(body) }))
  fetchFn.mockResolvedValueOnce(new Response(null, { status: 404 }))
  await expect(getClipJob(fetchFn, 'test', signal)).resolves.toBeNull()
  fetchFn.mockResolvedValueOnce(Response.json({ cancel_requested: true }))
  await cancelClip(fetchFn, 'test')
  expect(fetchFn).toHaveBeenLastCalledWith('/api/clip-export/cancel/test', { method: 'POST' })
  fetchFn.mockResolvedValueOnce(Response.json({ detail: { message: 'Library busy' } }, { status: 409 }))
  await expect(startClip(fetchFn, body)).rejects.toThrow('Library busy')
})
