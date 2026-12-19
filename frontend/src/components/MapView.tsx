import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Map, { Layer, Marker, NavigationControl, Source } from 'react-map-gl/maplibre'
import type { MapEvent, MapLayerMouseEvent, ViewStateChangeEvent } from 'react-map-gl/maplibre'
import type { Map as MapLibreMap } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { buildIndex, clustersFor, expansionZoom, type BBox } from '../clusters'
import { VECTOR_STYLE, SATELLITE_STYLE, HEATMAP_LAYER, heatmapData } from '../basemaps'
import {
  altitudeTitle,
  formatAltitude,
  TRACK_CASING_LAYER,
  TRACK_INACTIVE_CASING_LAYER,
  TRACK_INACTIVE_LINE_LAYER,
  TRACK_LINE_LAYER,
  nearestTrackTime,
  trackCollection,
  type LoadedVideoTrack,
  type ProjectedTrackSample,
  type TrackScrubEvent,
  type TrackScrubPhase,
} from '../flightTrack'
import type { AltitudeRef, LibraryFeature } from '../types'

const WORLD: BBox = [-180, -85, 180, 85]

interface Props {
  onAvailabilityChange?: (available: boolean) => void
  features: LibraryFeature[]
  // Clicking a single capture marker reports its file id so App can open it in the
  // lightbox. A cluster click is handled internally (zoom to expand) and never fires
  // this. Omitted (undefined) during re-tag placement so marker clicks are inert.
  onMarkerClick?: (id: number) => void
  // Re-tag placement mode (B8): when set, a map-background click reports the
  // clicked coordinate (lng, lat) instead of opening a marker.
  onMapClick?: (lng: number, lat: number) => void
  // Viewport-filtered panel: report the settled viewport bounds to App so the
  // side panel can list only captures on screen. Fired on the same
  // onLoad/onMoveEnd cadence as the internal cluster bbox (already debounced).
  onBoundsChange?: (bounds: BBox) => void
  // Location-filter panel: imperatively fit the camera to a place's bounding box.
  // `nonce` makes each pick a distinct value so re-picking the same place re-fires.
  // Done via map.fitBounds (a ref), NOT by lifting the controlled `view` state, so
  // the per-pan re-render stays inside MapView.
  flyTo?: { bbox: BBox; nonce: number }
  // Flight-track overlay: one video path outside flight grouping, or every available
  // path in the selected inferred flight. App owns fetch/state and identifies which
  // path belongs to the currently playing clip.
  tracks?: LoadedVideoTrack[] | null
  activeTrackId?: number | null
  // Shareable-URL camera restore: seeds the INITIAL view state only (read once
  // on mount); later prop changes are deliberately ignored — the camera is
  // driven by gestures/flyTo after that.
  initialView?: { longitude: number; latitude: number; zoom: number }
  // Report the settled camera (same moveend/onLoad cadence as onBoundsChange)
  // so App can mirror it into the URL hash.
  onViewChange?: (v: { longitude: number; latitude: number; zoom: number }) => void
  // Interpolated video-clock position. Follow mode recenters periodically without
  // changing the user's zoom level.
  activeTrackPosition?: [number, number] | null
  // Current clock value plus the reverse synchronization channel used when the
  // active drone marker is dragged along its timed telemetry route.
  activeTrackTime?: number | null
  onTrackScrub?: (event: TrackScrubEvent) => void
  followTrack?: boolean
  // Altitude (metres) at that same instant, shown beside the position token.
  // Null when the sidecar carries no height — the token still renders.
  activeTrackAltitude?: number | null
  // Datum for the readout above; drives its label so the number is never
  // ambiguous between height-above-takeoff and height-above-sea-level.
  altitudeRef?: AltitudeRef | null
}

export default function MapView({
  onAvailabilityChange,
  features,
  onMarkerClick,
  onMapClick,
  onBoundsChange,
  flyTo,
  tracks,
  activeTrackId,
  initialView,
  onViewChange,
  activeTrackPosition,
  activeTrackTime,
  onTrackScrub,
  followTrack = false,
  activeTrackAltitude,
  altitudeRef,
}: Props) {
  const index = useMemo(() => buildIndex(features), [features])
  const mapRef = useRef<MapLibreMap | null>(null)
  // The loaded map as STATE (not just a ref) so the moveend-listener effect
  // below re-runs when the map instance appears.
  const [mapObj, setMapObj] = useState<MapLibreMap | null>(null)
  // Camera state, seeded from a shared URL's `map=` hash when present (the
  // initializer runs once — later initialView changes are ignored by design).
  const [view, setView] = useState(
    initialView ?? { longitude: -98, latitude: 39, zoom: 3 },
  )
  const [bbox, setBbox] = useState<BBox>(WORLD)
  const [satellite, setSatellite] = useState(false)
  const [heatmap, setHeatmap] = useState(false)
  const [trackDragging, setTrackDragging] = useState(false)
  const lastFollowAt = useRef(0)
  const projectedTrack = useRef<ProjectedTrackSample[] | null>(null)
  const clusters = useMemo(() => clustersFor(index, bbox, view.zoom), [index, bbox, view.zoom])
  const heatData = useMemo(() => heatmapData(features), [features])
  const trackData = useMemo(
    () => trackCollection(tracks ?? [], activeTrackId ?? null),
    [tracks, activeTrackId],
  )
  const activeTrack = useMemo(
    () => tracks?.find((candidate) => candidate.fileId === activeTrackId) ?? null,
    [tracks, activeTrackId],
  )
  const canScrubTrack = Boolean(onTrackScrub && activeTrack && activeTrack.samples.length >= 2)

  const emitTrackScrub = useCallback((phase: TrackScrubPhase, lng: number, lat: number) => {
    const map = mapRef.current
    const samples = projectedTrack.current
    if (!map || !samples || !onTrackScrub) return
    const point = map.project([lng, lat])
    const timeS = nearestTrackTime(samples, point, activeTrackTime ?? samples[0].timeS)
    if (timeS !== null) onTrackScrub({ phase, timeS })
  }, [activeTrackTime, onTrackScrub])

  const syncBounds = useCallback((map: MapLibreMap) => {
    const b = map.getBounds()
    const next: BBox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]
    setBbox(next)
    onBoundsChange?.(next)
    // Same settled cadence for the URL-hash camera mirror: read the CAMERA off
    // the map (not the controlled `view` state, which react-map-gl may not have
    // round-tripped yet for programmatic moves like fitBounds).
    const c = map.getCenter()
    onViewChange?.({ longitude: c.lng, latitude: c.lat, zoom: map.getZoom() })
  }, [onBoundsChange, onViewChange])

  // Subscribe to maplibre's `moveend` DIRECTLY on the map, not via react-map-gl's
  // `onMoveEnd` prop. In controlled mode react-map-gl suppresses its own camera
  // callbacks while it applies a programmatic view change (its `_internalUpdate`
  // guard), so `onMoveEnd` never fires for a cluster-click zoom and the panel
  // would stay stale. A direct listener is not gated by that flag, so it fires for
  // BOTH user gestures and programmatic moves — and `getBounds()` is already
  // current because the move has finished. Registered in an effect (with cleanup)
  // so it never leaks and always closes over the CURRENT syncBounds.
  useEffect(() => {
    if (!mapObj) return
    const handler = () => syncBounds(mapObj)
    mapObj.on('moveend', handler)
    return () => {
      mapObj.off('moveend', handler)
    }
  }, [mapObj, syncBounds])

  // Fly to a picked place's bounding box. fitBounds drives onMove -> the direct
  // `moveend` listener (wired above) -> syncBounds, so the panel + clusters
  // refresh for the new viewport. maxZoom caps a single-pin (degenerate) bbox.
  useEffect(() => {
    const map = mapRef.current
    if (!map || !flyTo) return
    map.fitBounds(
      [
        [flyTo.bbox[0], flyTo.bbox[1]],
        [flyTo.bbox[2], flyTo.bbox[3]],
      ],
      { padding: 60, maxZoom: 15, duration: 800 },
    )
  }, [flyTo])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !followTrack || !activeTrackPosition || trackDragging) return
    const now = performance.now()
    if (now - lastFollowAt.current < 250) return
    lastFollowAt.current = now
    map.easeTo({
      center: activeTrackPosition,
      zoom: map.getZoom(),
      duration: 220,
      essential: true,
    })
  }, [activeTrackPosition, followTrack, trackDragging])

  return (
    <Map
      longitude={view.longitude}
      latitude={view.latitude}
      zoom={view.zoom}
      onMove={(e: ViewStateChangeEvent) =>
        setView({
          longitude: e.viewState.longitude,
          latitude: e.viewState.latitude,
          zoom: e.viewState.zoom,
        })
      }
      onLoad={(e: MapEvent) => {
        onAvailabilityChange?.(navigator.onLine)
        const map = e.target
        mapRef.current = map
        setMapObj(map) // arms the moveend-listener effect above
        syncBounds(map)
      }}
      onError={(event) => {
        // A single missing tile or glyph on a working map should not expand
        // the list to the entire library. A failed style or WebGL startup should.
        if (!navigator.onLine || !mapRef.current || !event.target?.isStyleLoaded()) {
          onAvailabilityChange?.(false)
        }
      }}
      onClick={(e: MapLayerMouseEvent) => onMapClick?.(e.lngLat.lng, e.lngLat.lat)}
      cursor={onMapClick ? 'crosshair' : undefined}
      mapStyle={satellite ? SATELLITE_STYLE : VECTOR_STYLE}
      style={{ position: 'absolute', inset: 0 }}
    >
      <NavigationControl position="top-left" />
      {/* Bottom-left overlay stack: view toggles above the marker legend. Anchored
          here (not top-right) because the file-list panel is a permanent right-edge
          fixture that would otherwise occlude the controls. */}
      <div className="map-overlay-bl">
        <div className="map-controls">
          <label>
            <input type="checkbox" checked={satellite} onChange={(e) => setSatellite(e.target.checked)} />
            Satellite
          </label>
          <label>
            <input type="checkbox" checked={heatmap} onChange={(e) => setHeatmap(e.target.checked)} />
            Heatmap
          </label>
        </div>
        {!heatmap && (
          <div className="map-legend">
            <span><i className="pin pin--legend" /> GPS</span>
            <span><i className="pin pin--inferred pin--legend" /> inferred</span>
            <span><i className="pin pin--manual pin--legend" /> manual</span>
            <span><i className="pin pin--panorama pin--legend" /> panorama</span>
          </div>
        )}
      </div>
      {heatmap && (
        <Source id="library-heat" type="geojson" data={heatData}>
          <Layer {...HEATMAP_LAYER} />
        </Source>
      )}
      {trackData.features.length > 0 && (
        <Source id="flight-track" type="geojson" data={trackData}>
          <Layer {...TRACK_INACTIVE_CASING_LAYER} />
          <Layer {...TRACK_INACTIVE_LINE_LAYER} />
          <Layer {...TRACK_CASING_LAYER} />
          <Layer {...TRACK_LINE_LAYER} />
        </Source>
      )}
      {/* Mark only the active video's takeoff; inactive tracks remain contextual lines
          so a many-clip flight does not fill the map with competing start tokens. */}
      {activeTrack && activeTrack.points.length >= 2 && (
        <Marker longitude={activeTrack.points[0][0]} latitude={activeTrack.points[0][1]} anchor="center">
          <div className="track-start" title="Current video takeoff (first GPS fix)" />
        </Marker>
      )}
      {!heatmap && clusters.map((c) => {
        const [lon, lat] = c.geometry.coordinates
        if ('cluster' in c.properties) {
          const { cluster_id, point_count } = c.properties
          return (
            <Marker
              key={`c${cluster_id}`}
              longitude={lon}
              latitude={lat}
              anchor="center"
              onClick={(ev) => {
                ev.originalEvent.stopPropagation()
                // Controlled camera move. The bounds refresh is handled by the direct
                // maplibre `moveend` listener wired in onLoad (react-map-gl's own
                // onMoveEnd is suppressed for this programmatic change).
                setView({ longitude: lon, latitude: lat, zoom: expansionZoom(index, cluster_id) })
              }}
            >
              <div className="cluster">{point_count}</div>
            </Marker>
          )
        }
        const props = c.properties
        // Panorama is keyed on capture_kind (its GPS is plain 'exif'), so it must
        // be tested before the gps_source variants (B12).
        const variant =
          props.capture_kind === 'panorama' ? ' pin--panorama'
          : props.gps_source === 'inferred' ? ' pin--inferred'
          : props.gps_source === 'manual' ? ' pin--manual' : ''
        const note =
          props.capture_kind === 'panorama' ? ' (panorama)'
          : props.gps_source === 'inferred' ? ' (inferred location)'
          : props.gps_source === 'manual' ? ' (manually placed)' : ''
        return (
          <Marker
            key={`p${props.id}`}
            longitude={lon}
            latitude={lat}
            anchor="center"
            onClick={(ev) => {
              // During re-tag placement onMarkerClick is undefined: don't swallow the
              // click, so it falls through to the map's onMapClick (pickLocation) and
              // a new location can be placed even directly on top of an existing pin.
              if (!onMarkerClick) return
              ev.originalEvent.stopPropagation()
              onMarkerClick(props.id)
            }}
          >
            <div className={`pin${variant}`} title={`${props.filename}${note}`} />
          </Marker>
        )
      })}
      {activeTrackPosition && (
        <Marker
          longitude={activeTrackPosition[0]}
          latitude={activeTrackPosition[1]}
          anchor="center"
          draggable={canScrubTrack}
          style={canScrubTrack ? { cursor: trackDragging ? 'grabbing' : 'grab' } : undefined}
          onDragStart={(event) => {
            const map = mapRef.current
            if (!map || !activeTrack || !onTrackScrub) return
            projectedTrack.current = activeTrack.samples.map((sample) => {
              const point = map.project([sample.lon, sample.lat])
              return { x: point.x, y: point.y, timeS: sample.time_s }
            })
            setTrackDragging(true)
            emitTrackScrub('start', event.lngLat.lng, event.lngLat.lat)
          }}
          onDrag={(event) => emitTrackScrub('move', event.lngLat.lng, event.lngLat.lat)}
          onDragEnd={(event) => {
            emitTrackScrub('end', event.lngLat.lng, event.lngLat.lat)
            projectedTrack.current = null
            setTrackDragging(false)
          }}
        >
          {/* The anchor box stays exactly the token's size; the altitude badge
              is absolutely positioned out of flow so a wider readout can never
              nudge the glyph off the coordinate it marks. */}
          <div className="track-drone-anchor">
            <div
              className="track-drone"
              title={canScrubTrack ? 'Drag to seek video' : 'Current drone position'}
              aria-label={canScrubTrack
                ? 'Current drone position; drag to seek video'
                : 'Current drone position'}
            >
              <span aria-hidden="true">✦</span>
            </div>
            {activeTrackAltitude != null && (
              <div
                className="track-altitude"
                title={altitudeTitle(altitudeRef)}
                aria-label={`${altitudeTitle(altitudeRef)}: ${formatAltitude(activeTrackAltitude)}`}
              >
                {formatAltitude(activeTrackAltitude)}
              </div>
            )}
          </div>
        </Marker>
      )}
    </Map>
  )
}
