// Pure flight inference and nested panel grouping. Flight identity is computed from
// the entire library and then reused while filters and the map viewport change.

import {
  bucketKey,
  bucketLabel,
  MONTHS,
  parseParts,
  type DateParts,
  type Granularity,
  type RowItem,
  type SortDir,
} from './dateGroups'
import { categoryOf, MEDIA_CATEGORIES, type MediaCategory } from './mediaFilter'
import type { LibraryFeature, ViewerSelection } from './types'

export const FLIGHT_CONTINUITY_MS = 2_000

export interface GroupingFilterState {
  granularity: Granularity
  subgroupFlights: boolean
  enabled: Set<MediaCategory>
  beforeFlight: Set<MediaCategory> | null
}

export interface FlightAssignment {
  key: string
  label: string
  summary: string
  startMs: number | null
  anchorDate: DateParts | null
  totalCount: number
}

export interface FlightGroup extends FlightAssignment {
  members: LibraryFeature[]
}

export interface FlightCatalog {
  assignments: ReadonlyMap<number, FlightAssignment>
  groups: ReadonlyMap<string, FlightGroup>
}

export interface PanelFlightGroup {
  key: string
  label: string
  summary: string
  startMs: number | null
  visibleFiles: LibraryFeature[]
  members: LibraryFeature[]
}

export interface FlightDateGroup {
  key: string
  label: string
  flights: PanelFlightGroup[]
}

interface LocalStamp {
  epochMs: number
  offsetMinutes: number
}

interface TimedVideo {
  feature: LibraryFeature
  stamp: LocalStamp
  endMs: number
}

interface FlightAccum {
  members: TimedVideo[]
  endMs: number
}

const LOCAL_ISO =
  /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(Z|[+-]\d{2}:\d{2})$/

function ordinaryVideo(f: LibraryFeature): boolean {
  return categoryOf(f.properties) === 'video'
}

// Parse the capture-site offset explicitly instead of relying on browser Date parsing.
// This accepts ExifTool's microseconds and rejects normalized invalid civil dates.
export function parseLocalStamp(value: string | null): LocalStamp | null {
  if (!value) return null
  const match = LOCAL_ISO.exec(value)
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const hour = Number(match[4])
  const minute = Number(match[5])
  const second = Number(match[6] ?? 0)
  const millisecond = Number((match[7] ?? '').slice(0, 3).padEnd(3, '0'))
  const zone = match[8]
  let offsetMinutes = 0
  if (zone !== 'Z') {
    const sign = zone[0] === '+' ? 1 : -1
    const offsetHour = Number(zone.slice(1, 3))
    const offsetMinute = Number(zone.slice(4, 6))
    if (offsetHour > 23 || offsetMinute > 59) return null
    offsetMinutes = sign * (offsetHour * 60 + offsetMinute)
  }

  const wallMs = Date.UTC(year, month - 1, day, hour, minute, second, millisecond)
  const check = new Date(wallMs)
  if (
    check.getUTCFullYear() !== year ||
    check.getUTCMonth() !== month - 1 ||
    check.getUTCDate() !== day ||
    check.getUTCHours() !== hour ||
    check.getUTCMinutes() !== minute ||
    check.getUTCSeconds() !== second
  ) return null
  return { epochMs: wallMs - offsetMinutes * 60_000, offsetMinutes }
}

function flightSummary(members: LibraryFeature[]): string {
  const count = `${members.length} clip${members.length === 1 ? '' : 's'}`
  let total = 0
  for (const { properties } of members) {
    const seconds = properties.duration_s
    if (!seconds || !Number.isFinite(seconds) || seconds < 0) return `${count} · duration unavailable`
    total += seconds
  }
  // Recorded time excludes gaps and includes both recordings of an overlap.
  const seconds = Math.round(total)
  const duration = [
    seconds >= 3600 && `${Math.floor(seconds / 3600)} h`,
    Math.floor(seconds / 60) % 60 > 0 && `${Math.floor(seconds / 60) % 60} min`,
    seconds % 60 > 0 && `${seconds % 60} s`,
  ].filter(Boolean).join(' ')
  return `${count} · ${duration || '<1 s'}`
}

function flightLabel(members: LibraryFeature[], precise = false): string {
  const first = members[0].properties
  const stamp = parseLocalStamp(first.capture_ts_local)
  const anchorDate = parseParts(first)
  // Map insertion order follows the flight. Pick the earliest of tied winners,
  // counting full place names before shortening them for the rail.
  const counts = new Map<string, number>()
  for (const { properties } of members) {
    const place = properties.place_string?.trim()
    if (place) counts.set(place, (counts.get(place) ?? 0) + 1)
  }
  let winner = ''
  for (const [place, count] of counts) {
    if (count > (counts.get(winner) ?? 0)) winner = place
  }
  const name = winner.split(',')[0].trim()
  let when = first.filename
  if (anchorDate) {
    const { year, month, day } = anchorDate
    when = `${MONTHS[month - 1].slice(0, 3)} ${day}`
    if (!name || !stamp || precise) when += `, ${year}`
    if (stamp) {
      const wall = new Date(stamp.epochMs + stamp.offsetMinutes * 60_000)
      const hour = wall.getUTCHours()
      const min = String(wall.getUTCMinutes()).padStart(2, '0')
      const sec = precise ? `:${String(wall.getUTCSeconds()).padStart(2, '0')}` : ''
      when += `, ${hour % 12 || 12}:${min}${sec} ${hour < 12 ? 'AM' : 'PM'}`
    }
  }
  return name ? `${name} · ${when}` : when
}

function flightGroup(members: LibraryFeature[]): FlightGroup {
  const first = members[0].properties
  return {
    key: `flight:${first.id}`,
    label: flightLabel(members),
    summary: flightSummary(members),
    startMs: parseLocalStamp(first.capture_ts_local)?.epochMs ?? null,
    anchorDate: parseParts(first),
    totalCount: members.length,
    members,
  }
}

function collisions(flights: FlightGroup[]) {
  const buckets = new Map<string, FlightGroup[]>()
  for (const flight of flights) {
    const bucket = buckets.get(flight.label)
    if (bucket) bucket.push(flight)
    else buckets.set(flight.label, [flight])
  }
  return [...buckets.values()].filter((bucket) => bucket.length > 1)
}

// Disambiguate across the library, even when a filter hides one of the namesakes.
function nameFlights(flights: FlightGroup[]): FlightCatalog {
  const assignments = new Map<number, FlightAssignment>()
  const groups = new Map<string, FlightGroup>()
  for (const bucket of collisions(flights)) {
    for (const group of bucket) group.label = flightLabel(group.members, true)
    for (const tied of collisions(bucket)) {
      tied.sort((a, b) => (a.startMs ?? 0) - (b.startMs ?? 0) ||
        a.members[0].properties.id - b.members[0].properties.id)
      tied.forEach((flight, i) => { flight.label += ` · #${i + 1}` })
    }
  }
  for (const group of flights) {
    groups.set(group.key, group)
    for (const file of group.members) assignments.set(file.properties.id, group)
  }
  return { assignments, groups }
}

export function buildFlightCatalog(features: LibraryFeature[]): FlightCatalog {
  const flights: FlightGroup[] = []
  const timed: TimedVideo[] = []

  for (const feature of features) {
    if (!ordinaryVideo(feature)) continue
    const stamp = parseLocalStamp(feature.properties.capture_ts_local)
    const duration = feature.properties.duration_s
    if (!stamp || duration === null || !Number.isFinite(duration) || duration <= 0) {
      flights.push(flightGroup([feature]))
      continue
    }
    timed.push({ feature, stamp, endMs: stamp.epochMs + duration * 1_000 })
  }

  timed.sort((a, b) =>
    a.stamp.epochMs - b.stamp.epochMs || a.feature.properties.id - b.feature.properties.id,
  )

  let current: FlightAccum | null = null
  for (const video of timed) {
    if (current && video.stamp.epochMs <= current.endMs + FLIGHT_CONTINUITY_MS) {
      current.members.push(video)
      current.endMs = Math.max(current.endMs, video.endMs)
      continue
    }
    if (current) flights.push(flightGroup(current.members.map((v) => v.feature)))
    current = { members: [video], endMs: video.endMs }
  }
  if (current) flights.push(flightGroup(current.members.map((v) => v.feature)))
  return nameFlights(flights)
}

// Compatibility view for callers/tests that need only per-file identity.
export function buildFlightIndex(features: LibraryFeature[]): FlightCatalog['assignments'] {
  return buildFlightCatalog(features).assignments
}

function fallbackPanelFlight(file: LibraryFeature): PanelFlightGroup {
  const group = flightGroup([file])
  return {
    key: group.key,
    label: group.label,
    summary: group.summary,
    startMs: group.startMs,
    visibleFiles: [file],
    members: group.members,
  }
}

// Nest the viewport subset beneath Day/Month/Year while retaining every flight's full
// member list. A cross-date flight is anchored to its first clip's date.
export function groupFlightsByDate(
  files: LibraryFeature[],
  catalog: FlightCatalog,
  granularity: Granularity,
  dir: SortDir,
): FlightDateGroup[] {
  const panels = new Map<string, PanelFlightGroup>()
  for (const file of files) {
    if (!ordinaryVideo(file)) continue
    const assignment = catalog.assignments.get(file.properties.id)
    const full = assignment ? catalog.groups.get(assignment.key) : undefined
    const existing = assignment ? panels.get(assignment.key) : undefined
    if (existing) existing.visibleFiles.push(file)
    else if (full) {
      panels.set(full.key, {
        key: full.key,
        label: full.label,
        summary: full.summary,
        startMs: full.startMs,
        visibleFiles: [file],
        members: full.members,
      })
    } else {
      const fallback = fallbackPanelFlight(file)
      panels.set(fallback.key, fallback)
    }
  }

  for (const panel of panels.values()) {
    const memberOrder = new Map<number, number>()
    panel.members.forEach((member, index) => memberOrder.set(member.properties.id, index))
    panel.visibleFiles.sort((a, b) =>
      (memberOrder.get(a.properties.id) ?? Number.MAX_SAFE_INTEGER) -
        (memberOrder.get(b.properties.id) ?? Number.MAX_SAFE_INTEGER),
    )
  }

  const dated = new Map<string, FlightDateGroup>()
  const undated: PanelFlightGroup[] = []
  for (const panel of panels.values()) {
    const assignment = catalog.assignments.get(panel.members[0].properties.id)
    const parts = assignment?.anchorDate ?? parseParts(panel.members[0].properties)
    if (!parts) {
      undated.push(panel)
      continue
    }
    const key = bucketKey(parts, granularity)
    const existing = dated.get(key)
    if (existing) existing.flights.push(panel)
    else dated.set(key, { key, label: bucketLabel(parts, granularity), flights: [panel] })
  }

  const sign = dir === 'desc' ? -1 : 1
  const compareFlights = (a: PanelFlightGroup, b: PanelFlightGroup) => {
    const idDelta = a.members[0].properties.id - b.members[0].properties.id
    if (a.startMs === null && b.startMs === null) return idDelta
    if (a.startMs === null) return 1
    if (b.startMs === null) return -1
    return (a.startMs - b.startMs) * sign || idDelta
  }
  const result = [...dated.values()].sort((a, b) =>
    a.key < b.key ? -sign : a.key > b.key ? sign : 0,
  )
  for (const group of result) group.flights.sort(compareFlights)
  if (undated.length > 0) {
    undated.sort(compareFlights)
    result.push({ key: '', label: 'Unknown date', flights: undated })
  }
  return result
}

export function buildFlightRowModel(groups: FlightDateGroup[], columns: number): RowItem[] {
  const cols = Math.max(1, Math.floor(columns) || 1)
  const rows: RowItem[] = []
  for (const dateGroup of groups) {
    rows.push({ kind: 'date-header', key: `h:${dateGroup.key}`, label: dateGroup.label })
    for (const flight of dateGroup.flights) {
      rows.push({
        kind: 'flight-header',
        key: `fh:${flight.key}`,
        flightKey: flight.key,
        label: flight.label,
        summary: flight.summary,
        visibleCount: flight.visibleFiles.length,
        totalCount: flight.members.length,
      })
      const rowCount = Math.ceil(flight.visibleFiles.length / cols)
      for (let offset = 0, row = 0; offset < flight.visibleFiles.length; offset += cols, row += 1) {
        const position = rowCount === 1
          ? 'only'
          : row === 0
            ? 'first'
            : row === rowCount - 1
              ? 'last'
              : 'middle'
        rows.push({
          kind: 'thumbs',
          key: `ft:${flight.key}:${offset}`,
          files: flight.visibleFiles.slice(offset, offset + cols),
          flightKey: flight.key,
          flightPosition: position,
        })
      }
    }
  }
  return rows
}

// Resolve a virtualized row target by flight identity instead of relying on a row
// index that can move when the date grouping, sort direction, or column count changes.
export function flightHeaderRowIndex(rows: RowItem[], flightKey: string): number {
  return rows.findIndex(
    (row) => row.kind === 'flight-header' && row.flightKey === flightKey,
  )
}

export function selectionForFlight(
  flight: Pick<FlightGroup, 'key' | 'label' | 'members'>,
  fileId: number,
): ViewerSelection {
  const index = flight.members.findIndex((member) => member.properties.id === fileId)
  return {
    files: flight.members,
    index: index < 0 ? 0 : index,
    flight: { key: flight.key, label: flight.label },
  }
}

// Resolve a map-marker video through the full catalog. Unlike the
// viewport panel, the catalog retains members outside the settled map bounds, so
// opening any member can preserve the complete inferred-flight context.
export function selectionForCatalogFlight(
  catalog: FlightCatalog,
  fileId: number,
): ViewerSelection | null {
  const assignment = catalog.assignments.get(fileId)
  const flight = assignment ? catalog.groups.get(assignment.key) : undefined
  return flight ? selectionForFlight(flight, fileId) : null
}

export function initialGroupingFilterState(): GroupingFilterState {
  return {
    granularity: 'month',
    subgroupFlights: false,
    enabled: new Set(MEDIA_CATEGORIES),
    beforeFlight: null,
  }
}

export function changeGranularity(
  state: GroupingFilterState,
  granularity: Granularity,
): GroupingFilterState {
  return granularity === state.granularity ? state : { ...state, granularity }
}

export function setFlightSubgroups(
  state: GroupingFilterState,
  enabled: boolean,
): GroupingFilterState {
  if (enabled === state.subgroupFlights) return state
  if (enabled) {
    return {
      ...state,
      subgroupFlights: true,
      enabled: new Set<MediaCategory>(['video']),
      beforeFlight: new Set(state.enabled),
    }
  }
  return {
    ...state,
    subgroupFlights: false,
    enabled: new Set(state.beforeFlight ?? MEDIA_CATEGORIES),
    beforeFlight: null,
  }
}

export function toggleGroupingCategory(
  state: GroupingFilterState,
  category: MediaCategory,
): GroupingFilterState {
  if (state.subgroupFlights) return state
  const enabled = new Set(state.enabled)
  if (enabled.has(category)) enabled.delete(category)
  else enabled.add(category)
  return { ...state, enabled }
}
