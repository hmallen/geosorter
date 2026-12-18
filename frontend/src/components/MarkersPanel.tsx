import { useMemo, useState } from 'react'
import { formatMarkerTime, groupMarkers, type VideoMarker } from '../videoMarkers'
import type { LibraryFeature } from '../types'
import type { FlightCatalog } from '../flightGroups'
import MarkerDelete from './MarkerDelete'

interface Props {
  markers: VideoMarker[]
  features: LibraryFeature[]
  flights: FlightCatalog['assignments']
  onDelete?: (id: number) => Promise<void>
  loading: boolean
  error: string | null
  onRetry: () => void
  onClose: () => void
  onPick: (marker: VideoMarker) => void
}

export default function MarkersPanel({ markers, features, flights, loading, error, onRetry, onClose, onPick, onDelete }: Props) {
  const [query, setQuery] = useState('')
  const groups = useMemo(() => groupMarkers(markers, features, query, flights), [markers, features, query, flights])
  return <section className="location-panel markers-panel" aria-label="All video markers">
    <div className="panel-head"><strong>Markers</strong><button onClick={onClose} aria-label="Close markers">×</button></div>
    <input className="location-search" aria-label="Filter video markers" placeholder="Search flights, filenames or notes" value={query} onChange={(e) => setQuery(e.target.value)} />
    {loading && <p role="status">Loading markers…</p>}
    {error && <p role="alert">{error} <button onClick={onRetry}>Retry</button></p>}
    {!loading && !error && groups.length === 0 && <p className="inbox-note">{query ? 'No matching markers.' : 'No markers yet. Open a video to add one.'}</p>}
    <div className="marker-groups">{groups.map(({ file, title, markers: items }) => <section key={file.properties.id}>
      <h3>{title || file.properties.filename}</h3>
      {title && title !== file.properties.filename && <small>{file.properties.filename}</small>}
      <ul className="marker-list">{items.map((marker) => <li key={marker.id}>
        <button className="marker-jump" onClick={() => onPick(marker)}>
          <time>{formatMarkerTime(marker.time_s)}</time><span>{marker.note || 'Untitled marker'}</span>
        </button>
        {onDelete && <MarkerDelete filename={file.properties.filename} marker={marker} onDelete={onDelete} />}
      </li>)}</ul>
    </section>)}</div>
  </section>
}
