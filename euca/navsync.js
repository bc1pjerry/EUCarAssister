'use strict'

// A GPS window is an ordered excerpt of the game's route. Never fill gaps or
// look for a path to a job, a map label or the end of the received window.
class GameRoute {
  constructor(rows, paths, turns, ferries) {
    this.rows = rows
    this.paths = paths
    this.turns = turns
    this.ferries = ferries
    this.receive(null, null)
  }

  receive(data, fix) {
    this.data = fix ? data : null
    let gps = this.data?.gps
    const old = this.window
    this.state = gps?.state || 'unavailable'
    this.position = this.hint = null
    // Delta responses may reuse only the exact segment we last accepted.
    // A cache miss drops the request header, fetching a complete window next time.
    if (this.state === 'ok' && gps.nodes === undefined && old &&
        gps.revision === old.revision && gps.offset === old.offset && gps.total === old.total)
      gps = { ...gps, nodes: old.nodes }
    if (this.state === 'ok' &&
        (typeof gps.revision !== 'string' || !/^[\x21-\x7e]{1,128}$/.test(gps.revision) ||
         !Number.isSafeInteger(gps.offset) || gps.offset < 0 ||
         !Number.isSafeInteger(gps.total) || !Array.isArray(gps.nodes) ||
         !gps.nodes.length || gps.nodes.length > 192 ||
         gps.offset + gps.nodes.length > gps.total)) this.state = 'unknown'
    if (this.state !== 'ok') {
      this.window = null
      this.parts = []
    } else {
      if (!old || old.revision !== gps.revision || old.offset !== gps.offset ||
          old.total !== gps.total || old.nodes.length !== gps.nodes.length ||
          (gps.nodes !== old.nodes && old.nodes.some((id, i) => id !== gps.nodes[i]))) this.build(gps)
      this.locate(fix, gps.cursor)
    }
    this.live = this.state !== 'inactive' && (this.parts.length > 0 ||
      this.data?.distance > 0 || !!this.data?.trace)
  }

  // The base map draws roads in either direction. Highlight only confirmed
  // directed connections between two consecutive game-provided nodes.
  edge(a, b) {
    const row = this.rows[a]
    if (!Number.isInteger(a) || !Number.isInteger(b) || !row || !this.rows[b] || a === b) return
    const id = a * this.rows.length + b
    const line = this.paths.get(id)
    if (!line || this.ferries.has(id)) return
    for (const links of [row[3], row[4]]) {
      for (let i = 0; i < links.length; i += 2) {
        if (links[i] >> 1 === b) return { line, turn: this.turns.get(id) }
      }
    }
  }

  build({ revision, offset, total, nodes }) {
    this.window = { revision, offset, total, nodes: nodes.slice() }
    this.parts = []
    this.gaps = false
    let part = null
    for (let i = 1; i < nodes.length; i++) {
      const a = nodes[i - 1], b = nodes[i]
      const edge = this.edge(a, b)
      if (!edge) {
        this.gaps = true
        part = null
        continue
      }
      if (!part) {
        part = { points: [this.rows[a]], arc: [0], ends: [], hints: [] }
        this.parts.push(part)
      }
      const { line, turn } = edge
      if (turn && Number.isFinite(turn.degrees) && Math.abs(turn.degrees) <= 180) {
        const { degrees, count, mask } = turn
        const lanes = Number.isInteger(count) && count >= 2 && count <= 6 &&
          Number.isInteger(mask) && mask > 0 && mask < (1 << count) - 1
        if (lanes || Math.abs(degrees) >= 12)
          part.hints.push({ d: part.arc.at(-1), degrees, count: lanes ? count : 0, mask })
      }
      const pts = line.a === a ? line.pts : line.pts.slice().reverse()
      for (let j = 1; j < pts.length; j++) {
        const length = dist(pts[j - 1], pts[j])
        part.arc.push(part.arc.at(-1) + length)
        part.points.push(pts[j])
        part.ends.push(i)
      }
    }
  }

  // Cursor is a distance-based estimate. Require a nearby, aligned position
  // on the same uninterrupted run before offering any inferred guidance.
  locate(fix, cursor) {
    if (cursor != null && (!Number.isInteger(cursor) || cursor < 0 ||
        cursor >= this.window.nodes.length)) return
    const matches = []
    for (const part of this.parts) {
      if (cursor != null && (Math.max(1, cursor) < part.ends[0] || cursor > part.ends.at(-1))) continue
      for (let i = 0; i < part.ends.length; i++) {
        if (cursor != null && Math.abs(part.ends[i] - cursor) > 2) continue
        const a = part.points[i], b = part.points[i + 1]
        if (part.arc[i + 1] === part.arc[i]) continue
        const projected = project(fix, a, b)
        if (!projected) continue
        const { d, alignment, f, foot } = projected
        if (!(d < 22 && alignment > .7)) continue
        const along = part.arc[i] + f * (part.arc[i + 1] - part.arc[i])
        matches.push({ part, i, along, foot, score: d + 10 * (1 - alignment) })
      }
    }
    matches.sort((a, b) => a.score - b.score)
    const best = matches[0]
    if (!best || matches.some((m) => m.score < best.score + 5 &&
        (m.part !== best.part || Math.abs(m.along - best.along) > 24))) return
    this.position = best
    const next = best.part.hints.find((h) => h.d >= best.along)
    if (next) this.hint = { ...next, d: next.d - best.along }
  }

  // Only report an issue when it affects the currently visible guidance.
  issue() {
    if (this.state === 'inactive') return ''
    if (this.state === 'map') return '地图需更新'
    if (this.state === 'stale') return '路线已过期'
    if (this.state === 'ok') {
      if (!this.parts.length) return '路线未匹配'
      return this.gaps && !this.position ? '路线不完整' : ''
    }
    if (this.data?.trace) return ''
    if (this.data?.legacy) return '插件需更新'
    if (this.state === 'unavailable') return '路线不可用'
    return '路线未知'
  }

  paintTrace(visible) {
    // A screen-relative trace is always shown separately from the mapped route.
    const trace = visible && !this.parts.length && this.data?.trace
    const graphic = $('#game-shape')
    graphic.hidden = !trace
    if (!trace) {
      $('#game-panel').classList.remove('expanded')
      graphic.setAttribute('aria-expanded', 'false')
      $('#game-path').removeAttribute('points')
      return
    }
    const pts = trace.points
    const range = Math.max(1, ...pts.map(([x, y]) => Math.max(Math.abs(x) * 1.55, -y)))
    $('#game-path').setAttribute('points',
      pts.map(([x, y]) => [x * 62 / range, y * 62 / range].join(',')).join(' '))
  }
}
