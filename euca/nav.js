'use strict'
const cn = {
  Aberdeen: '阿伯丁',
  Amsterdam: '阿姆斯特丹',
  Antwerp: '安特卫普',
  Berlin: '柏林',
  Bern: '伯尔尼',
  Birmingham: '伯明翰',
  Bratislava: '布拉迪斯拉发',
  Bremen: '不来梅',
  Brno: '布尔诺',
  Brussels: '布鲁塞尔',
  Calais: '加来',
  Cambridge: '剑桥',
  Cardiff: '卡迪夫',
  Carlisle: '卡莱尔',
  Dijon: '第戎',
  Dortmund: '多特蒙德',
  Dover: '多佛',
  Dresden: '德累斯顿',
  Duisburg: '杜伊斯堡',
  Düsseldorf: '杜塞尔多夫',
  Edinburgh: '爱丁堡',
  Eindhoven: '埃因霍温',
  Erfurt: '埃尔福特',
  Felixstowe: '费利克斯托',
  'Frankfurt am Main': '法兰克福',
  Geneva: '日内瓦',
  Glasgow: '格拉斯哥',
  Graz: '格拉茨',
  Grimsby: '格里姆斯比',
  Groningen: '格罗宁根',
  Hamburg: '汉堡',
  Hanover: '汉诺威',
  Innsbruck: '因斯布鲁克',
  Kassel: '卡塞尔',
  Kiel: '基尔',
  'Klagenfurt am Wörthersee': '克拉根福',
  Cologne: '科隆',
  Leipzig: '莱比锡',
  Liège: '列日',
  Lille: '里尔',
  Linz: '林茨',
  Liverpool: '利物浦',
  London: '伦敦',
  Luxembourg: '卢森堡',
  Lyon: '里昂',
  Magdeburg: '马格德堡',
  Manchester: '曼彻斯特',
  Mannheim: '曼海姆',
  Metz: '梅斯',
  Milan: '米兰',
  Munich: '慕尼黑',
  'Newcastle upon Tyne': '纽卡斯尔',
  Nuremberg: '纽伦堡',
  Osnabrück: '奥斯纳布吕克',
  Paris: '巴黎',
  Plymouth: '普利茅斯',
  Poznań: '波兹南',
  Prague: '布拉格',
  Reims: '兰斯',
  Rostock: '罗斯托克',
  Rotterdam: '鹿特丹',
  Salzburg: '萨尔茨堡',
  Sheffield: '谢菲尔德',
  Southampton: '南安普敦',
  Strasbourg: '斯特拉斯堡',
  Stuttgart: '斯图加特',
  Swansea: '斯旺西',
  Szczecin: '什切青',
  Turin: '都灵',
  Travemünde: '特拉沃明德',
  Trieste: '的里雅斯特',
  Venice: '威尼斯',
  Verona: '维罗纳',
  Vienna: '维也纳',
  Wrocław: '弗罗茨瓦夫',
  Zürich: '苏黎世',
  Winsen: '温森',
  Akureyri: '阿克雷里',
  Blönduós: '布伦迪欧斯',
  Borgarnes: '博尔加内斯',
  Egilsstaðir: '埃伊尔斯塔济',
  'Höfn í Hornafirði': '霍芬',
  Hólmavík: '霍尔马维克',
  Húsavík: '胡萨维克',
  Ísafjörður: '伊萨菲厄泽',
  Keflavík: '凯夫拉维克',
  Ólafsvík: '奥拉夫斯维克',
  Patreksfjörður: '帕特雷克斯菲厄泽',
  Reykjavík: '雷克雅未克',
  Selfoss: '塞尔福斯',
  Þórshöfn: '索尔斯港',
  Werlte: '韦尔特',
}
function nearest(p, max) {
  let best = -1
  for (let i = 0; i < rows.length; i++) {
    const n = rows[i]
    if (!n[2] || Math.abs(n[0] - p[0]) > max) continue
    const d = dist(n, p)
    if (d < max) {
      best = i
      max = d
    }
  }
  return best
}
// A state is a node and its travel direction. Never reverse inside a junction.
function route(start, end, bearing, target, seed) {
  if (start < 0 || end < 0) return []
  const costs = new Float64Array(rows.length * 2).fill(Infinity)
  const prev = new Int32Array(costs.length).fill(-1),
    heap = []
  function push(id, cost, parent) {
    if (cost >= costs[id]) return
    costs[id] = cost
    prev[id] = parent
    let i = heap.length
    while (i && heap[(i - 1) >> 1][0] > cost) {
      heap[i] = heap[(i - 1) >> 1]
      i = (i - 1) >> 1
    }
    heap[i] = [cost, id]
  }
  function trace(id) {
    const result = []
    for (let k = id; k >= 0; k = prev[k]) result.push(point(k))
    return result.reverse()
  }
  if (seed != null) push(seed, 0, -1)
  else {
    push(start * 2, 0, -1)
    push(start * 2 + 1, 0, -1)
  }
  while (heap.length) {
    const [cost, id] = heap[0],
      tail = heap.pop()
    if (heap.length) {
      let i = 0
      while (2 * i + 1 < heap.length) {
        let j = 2 * i + 1
        if (j + 1 < heap.length && heap[j + 1][0] < heap[j][0]) j++
        if (heap[j][0] >= tail[0]) break
        heap[i] = heap[j]
        i = j
      }
      heap[i] = tail
    }
    if (cost !== costs[id]) continue
    if (id >> 1 === end) return trace(id)
    const a = point(id),
      edges = a[3 + (id & 1)]
    for (let j = 0; j < edges.length; j += 2) {
      const b = point(edges[j])
      if (
        seed == null &&
        cost === 0 &&
        bearing != null &&
        Math.cos(Math.atan2(b[0] - a[0], a[1] - b[1]) - bearing) < -0.35
      )
        continue
      push(edges[j], cost + edges[j + 1], id)
    }
  }
  // A city centre may snap to an isolated service road.
  if (target) {
    let best = 1000,
      chosen = -1
    for (let id = 0; id < costs.length; id++) {
      if (!Number.isFinite(costs[id]) || !point(id)[2]) continue
      const d = dist(target, point(id))
      if (d < best) {
        best = d
        chosen = id
      }
    }
    if (chosen >= 0) return trace(chosen)
  }
  return []
}

const $ = (s) => document.querySelector(s)
const canvas = $('canvas'),
  ctx = canvas.getContext('2d'),
  dialog = $('dialog')
const token = location.hash.slice(1)
async function request(path, ms) {
  const control = new AbortController(),
    timer = setTimeout(() => control.abort(), ms)
  try {
    const res = await fetch(path, { headers: { Authorization: 'Bearer ' + token }, signal: control.signal })
    if (!res.ok) throw Error(res.status)
    return await res.json()
  } finally {
    clearTimeout(timer)
  }
}
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1])
const point = (i) => rows[i >> 1]
const key = (a, b) => a * rows.length + b
const metric = (d) => (d < 1000 ? Math.round(d) + ' 米' : (d / 1000).toFixed(1) + ' 公里')
const paths = new Map(),
  turns = new Map(),
  grid = new Map(),
  ferries = new Set(),
  segments = [],
  polygons = []
const stopKinds = {
  gas_ico: '加油站',
  parking_ico: '停车区',
  service_ico: '维修站',
  garage_large_ico: '车库',
}
const stops = []
let rows,
  cities,
  version,
  center,
  home,
  fix = null,
  online = false,
  follow = true,
  rotate = true,
  scale = 0.047,
  angle = 0
let goal = null,
  active = false,
  track = [],
  progress = [],
  hints = [],
  cursor = 0,
  travel = 0,
  total = 0,
  lastPlan = 0
let notice = '',
  msgTimer,
  scheduled = false,
  previewOrigin = null
function toast(t) {
  $('#message').textContent = t
  $('#message').hidden = false
  clearTimeout(msgTimer)
  msgTimer = setTimeout(() => ($('#message').hidden = true), 2600)
}

// The graph stores only endpoints. Use the road tangents for curved highway spans.
function shape(a, b, ta, tb) {
  const len = dist(a, b),
    dir = Math.atan2(b[1] - a[1], b[0] - a[0])
  const bend = Math.abs(Math.sin(ta - dir)) + Math.abs(Math.sin(tb - dir))
  const points = [a]
  const count = Math.min(20, Math.ceil(Math.sqrt(len * bend * 0.6)))
  for (let i = 1; i < count; i++) {
    const u = i / count,
      v = 1 - u,
      f = u * u * (3 - 2 * u)
    points.push(
      [Math.cos, Math.sin].map(
        (fn, k) => a[k] + f * (b[k] - a[k]) + len * u * v * (v * fn(ta) - u * fn(tb)),
      ),
    )
  }
  points.push(b)
  return points
}
function bounds(points) {
  let l = Infinity,
    t = Infinity,
    r = -Infinity,
    b = -Infinity
  for (const [x, y] of points) {
    l = Math.min(l, x)
    r = Math.max(r, x)
    t = Math.min(t, y)
    b = Math.max(b, y)
  }
  return { l, r, t, bottom: b }
}
function addLine(a, b, major, pts, road) {
  const line = { a, b, major, pts, road, ...bounds(pts) }
  paths.set(key(a, b), line)
  paths.set(key(b, a), line)
  segments.push(line)
  for (let x = Math.floor(line.l / 1000); x <= Math.floor(line.r / 1000); x++)
    for (let y = Math.floor(line.t / 1000); y <= Math.floor(line.bottom / 1000); y++) {
      const id = x * 10000 + y
      if (!grid.has(id)) grid.set(id, [])
      grid.get(id).push(line)
    }
}
function nearby([x, y], radius) {
  if (radius > 12000) return segments
  const set = new Set()
  for (let i = Math.floor((x - radius) / 1000); i <= Math.floor((x + radius) / 1000); i++)
    for (let j = Math.floor((y - radius) / 1000); j <= Math.floor((y + radius) / 1000); j++)
      for (const line of grid.get(i * 10000 + j) || []) set.add(line)
  return set
}
function prepare(extra) {
  for (const [id, icons] of extra.stops) {
    const types = icons.map((icon) => stopKinds[icon]).filter(Boolean)
    if (types.length) stops.push([types.join(' · '), rows[id][0], rows[id][1], '', id])
  }
  for (const kind of Object.values(stopKinds)) {
    const button = document.createElement('button')
    button.textContent = kind
    button.onclick = () => {
      $('input').value = kind
      results()
    }
    $('#filters').append(button)
  }
  const majorNodes = new Set()
  for (const [a, b, main, ta, tb] of extra.roads) {
    addLine(a, b, main, shape(rows[a], rows[b], ta, tb), true)
    if (main) {
      majorNodes.add(a)
      majorNodes.add(b)
    }
  }
  for (const [a, b, degrees, count, mask] of extra.turns) turns.set(key(a, b), { degrees, count, mask })
  for (const [a, b] of extra.ferries) ferries.add(key(a, b))
  for (const [kind, ...pts] of extra.areas) polygons.push({ kind, pts, ...bounds(pts) })
  rows.forEach((a, i) => {
    a.id = i
    for (const links of [a[3], a[4]])
      for (let j = 0; j < links.length; j += 2) {
        const n = links[j] >> 1,
          b = rows[n],
          id = key(i, n)
        if (paths.has(id) || ferries.has(id) || dist(a, b) > 2500) continue
        addLine(i, n, Number(majorNodes.has(i) && majorNodes.has(n)), [a, b], false)
      }
  })
}
function project(p, a, b) {
  const dx = b[0] - a[0],
    dy = b[1] - a[1]
  const f = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy || 1)))
  const foot = [a[0] + f * dx, a[1] + f * dy]
  return { foot, d: dist(p, foot), f, alignment: Math.cos(Math.atan2(dx, -dy) - p[2]) }
}
function destinationState(a, b) {
  for (const edges of [rows[a][3], rows[a][4]])
    for (let j = 0; j < edges.length; j += 2) if (edges[j] >> 1 === b) return edges[j]
  return null
}
function match(p) {
  let score = 42,
    best = null
  for (const line of nearby(p, 55)) {
    if (!line.road) continue
    const pts = line.pts
    for (let i = 1; i < pts.length; i++) {
      const { foot, d, alignment } = project(p, pts[i - 1], pts[i])
      const rank = d + 18 * (1 - Math.abs(alignment))
      if (rank >= score || Math.abs(alignment) < 0.6) continue
      const [a, b] = alignment > 0 ? [line.a, line.b] : [line.b, line.a]
      const seed = destinationState(a, b)
      if (seed == null) continue
      score = rank
      best = { seed, b, prefix: [foot, ...(alignment > 0 ? pts.slice(i, -1) : pts.slice(1, i).reverse())] }
    }
  }
  return best
}

function resetPath() {
  track = []
  progress = []
  hints = []
  cursor = travel = total = 0
}
function plan() {
  resetPath()
  lastPlan = Date.now()
  const start = fix || previewOrigin || center,
    target = goal.slice(1, 3)
  const matched = fix && match(fix)
  // Service areas and dropped pins must never fall back to a different destination.
  const exact = goal[4] != null
  const nodes = route(
    matched?.b ?? nearest(start, fix ? 65 : 1800),
    exact ? goal[4] : nearest(target, 1800),
    fix?.[2],
    exact ? null : target,
    matched?.seed,
  )
  notice = nodes.length ? '' : '附近无可用路线'
  if (!nodes.length) return
  function add(p) {
    if (track.length) total += dist(track.at(-1), p)
    track.push(p)
    progress.push(total)
  }
  if (matched) matched.prefix.forEach(add)
  add(nodes[0])
  for (let i = 1; i < nodes.length; i++) {
    const a = nodes[i - 1].id,
      b = nodes[i].id,
      id = key(a, b),
      turn = turns.get(id)
    if (ferries.has(id)) hints.push({ d: total, ferry: true })
    if (turn && (turn.count || Math.abs(turn.degrees) >= 12)) hints.push({ ...turn, d: total })
    const line = paths.get(id)
    if (line?.pts.length > 2) {
      const inner = line.pts.slice(1, -1)
      if (line.a !== a) inner.reverse()
      inner.forEach(add)
    }
    add(nodes[i])
  }
}
function overview() {
  if (!track.length) return
  follow = false
  const { l, r, t, bottom: b } = bounds(track),
    wide = innerHeight <= 550 && innerWidth > innerHeight
  const left = wide ? Math.min(330, innerWidth * 0.47) + 52 : 42,
    right = 92
  const top = wide ? 32 : active ? 190 : 100,
    bottom = wide ? 32 : 210
  const w = Math.max(70, innerWidth - left - right),
    h = Math.max(90, innerHeight - top - bottom)
  scale = Math.max(0.001, Math.min(0.55, w / (r - l + 1), h / (b - t + 1)))
  center = [(l + r) / 2 + (right - left) / 2 / scale, (t + b) / 2 + (bottom - top) / 2 / scale]
  render()
}
function selectGoal(city) {
  dialog.close()
  if (!fix && !goal) previewOrigin = center.slice()
  goal = city
  active = false
  plan()
  if (track.length) overview()
  else toast(notice)
  render()
}
function endRoute() {
  active = false
  goal = null
  previewOrigin = null
  resetPath()
  notice = ''
  follow = true
  scale = fix ? 0.82 : 0.047
  if (!fix) center = home.slice()
  render()
}
function begin() {
  if (!fix || !goal) return
  plan()
  if (!track.length) {
    toast(notice)
    render()
    return
  }
  active = true
  follow = true
  rotate = true
  scale = 0.84
  advance()
  render()
}
function advance() {
  if (!active || !fix) return
  if (track.length && dist(fix, track.at(-1)) < 30 && total - travel < 120) {
    endRoute()
    toast('已到达目的地附近')
    return
  }
  let best = Infinity,
    index = cursor,
    along = travel
  for (let i = cursor; i < track.length - 1 && progress[i] < travel + 140; i++) {
    const { d, alignment, f } = project(fix, track[i], track[i + 1])
    const score = d + ((fix[3] || 0) > 6 ? 12 * (1 - alignment) : 0)
    if (score < best) {
      best = score
      index = i
      along = progress[i] + f * (progress[i + 1] - progress[i])
    }
  }
  if (best > 48) {
    resetPath()
    if (Date.now() - lastPlan > 2200) plan()
    else if (!notice) notice = '偏离路线，重新规划中'
  } else {
    cursor = index
    travel = along
  }
}
const arrows = {
  straight: 'M24 43V6M10 20 24 6 38 20',
  right: 'M10 43V25Q10 16 19 16H42M30 4 42 16 30 28',
  left: 'M38 43V25Q38 16 29 16H6M18 4 6 16 18 28',
  slight: 'M11 43V30L35 6M17 6H35V24',
  bear: 'M37 43V30L13 6M31 6H13V24',
  uturn: 'M36 43V18A12 12 0 0 0 12 18V33M3 24 12 33 21 24',
  finish: 'M9 43V6M9 8H40L32 17 40 26H9',
}
function guidance() {
  const hint = hints.find((h) => h.d >= travel - 2)
  const d = Math.max(0, (hint?.d ?? total) - travel),
    deg = hint?.degrees || 0
  let [action, icon] =
    Math.abs(deg) >= 155
      ? ['掉头', 'uturn']
      : deg >= 42
        ? ['右转', 'right']
        : deg <= -42
          ? ['左转', 'left']
          : deg >= 12
            ? ['向右前方行驶', 'slight']
            : deg <= -12
              ? ['向左前方行驶', 'bear']
              : ['直行', 'straight']
  if (!hint) [action, icon] = ['到达目的地附近', 'finish']
  if (hint?.ferry) [action, icon] = ['前往渡口', 'finish']
  if (!track.length) [action, icon] = [notice, 'straight']
  $('#maneuver').setAttribute('d', arrows[icon])
  $('#instruction').textContent = track.length ? metric(d) + '后' : action
  $('#approach').textContent = track.length ? action + ' · 前往' + goal[0] : '等待可用路线'
  const lanes = $('#lanes')
  const show = hint?.count > 0 && d < 450 && d > 3
  lanes.hidden = !show
  if (show) {
    const signature = hint.d + ':' + hint.count + ':' + hint.mask + ':' + icon
    if (lanes.dataset.key === signature) return
    lanes.dataset.key = signature
    const label = document.createElement('span')
    label.textContent = '推荐车道'
    lanes.replaceChildren(label)
    for (let i = 0; i < hint.count; i++) {
      const box = document.createElement('b')
      if (hint.mask & (1 << i)) {
        box.className = 'on'
        box.textContent = { left: '↰', right: '↱', slight: '↗', bear: '↖', uturn: '↶' }[icon] || '↑'
      } else box.textContent = '·'
      lanes.append(box)
    }
  }
}
function ui() {
  $('#search').hidden = active
  $('#guide').hidden = !active
  $('#query').textContent = goal ? goal[0] + ' · 更换' : '搜索目的城市或服务区'
  document.body.classList.toggle('route', !!goal)
  $('#overview').hidden = !track.length
  $('#actions').hidden = !goal
  $('#end').textContent = active ? '结束导航' : '取消'
  $('#go').disabled = !fix || !track.length
  $('#go').textContent = active
    ? follow
      ? '路线全览'
      : '继续跟随'
    : !fix
      ? '等待游戏定位'
      : !track.length
        ? '无可用路线'
        : '开始导航'
  $('#speed').textContent = fix?.[3] ?? '—'
  $('#limit').textContent = fix?.[4] ?? '—'
  $('#limit').classList.toggle('unknown', !fix?.[4])
  $('#status').classList.toggle('live', !!fix)
  $('#title').textContent = goal
    ? notice || (active ? '剩余 ' : '全程 ') + metric(Math.max(0, total - travel))
    : fix
      ? '自由驾驶'
      : online
        ? '地图浏览'
        : '连接已中断'
  $('#status').textContent = !online
    ? '定位未知 · 正在重新连接'
    : !fix
      ? goal
        ? '路线预览 · 定位未知'
        : '定位未知 · 地图中心为起点'
      : goal
        ? active
          ? '独立导航 · 路口提示为推算'
          : '游戏定位 · 独立规划'
        : '已定位 · 欧卡 ' + version
  $('#cross').hidden = !!fix || !!goal
  if (active) guidance()
}
function render() {
  if (scheduled || !center) return
  scheduled = true
  requestAnimationFrame(() => {
    scheduled = false
    ui()
    draw()
  })
}
function origin() {
  const wide = innerHeight <= 550 && innerWidth > innerHeight
  return [
    follow && wide && fix ? innerWidth * 0.67 : innerWidth / 2,
    follow && active && !wide ? innerHeight * 0.59 : innerHeight / 2,
  ]
}
function draw() {
  const w = innerWidth,
    h = innerHeight,
    k = Math.min(2, devicePixelRatio)
  if (canvas.width !== Math.round(w * k) || canvas.height !== Math.round(h * k)) {
    canvas.width = Math.round(w * k)
    canvas.height = Math.round(h * k)
  }
  ctx.setTransform(k, 0, 0, k, 0, 0)
  ctx.fillStyle = '#e7f0e5'
  ctx.fillRect(0, 0, w, h)
  if (follow && fix) center = fix.slice(0, 2)
  angle = follow && fix && rotate ? -fix[2] : 0
  $('#compass svg').style.transform = 'rotate(' + angle + 'rad)'
  const unit =
    [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000].find(
      (d) => d * scale >= 40,
    ) || 100000
  $('#scale').style.width = unit * scale + 'px'
  $('#scale').textContent = metric(unit)
  const [ox, oy] = origin(),
    co = Math.cos(angle),
    sn = Math.sin(angle)
  function screen([x, y]) {
    const dx = (x - center[0]) * scale,
      dy = (y - center[1]) * scale
    return [ox + dx * co - dy * sn, oy + dx * sn + dy * co]
  }
  const radius = Math.hypot(Math.max(ox, w - ox), Math.max(oy, h - oy)) / scale
  const visible = (o) =>
    o.l < center[0] + radius &&
    o.r > center[0] - radius &&
    o.t < center[1] + radius &&
    o.bottom > center[1] - radius
  ctx.save()
  ctx.translate(ox, oy)
  ctx.rotate(angle)
  ctx.scale(scale, scale)
  ctx.translate(-center[0], -center[1])
  ctx.lineCap = ctx.lineJoin = 'round'
  function ink(color, width) {
    ctx.strokeStyle = color
    ctx.lineWidth = width / scale
    ctx.stroke()
  }
  function line(pts) {
    ctx.moveTo(pts[0][0], pts[0][1])
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1])
  }
  if (scale > 0.018)
    for (const poly of polygons) {
      if (!visible(poly)) continue
      ctx.beginPath()
      line(poly.pts)
      ctx.closePath()
      ctx.fillStyle = ['#e0e4e8', '#eef0ef', '#d9e2e6', '#c7e5c7'][poly.kind] || '#dfe6e8'
      ctx.fill()
    }
  const groups = [[], []]
  for (const segment of nearby(center, radius)) {
    if (visible(segment)) groups[segment.major].push(segment)
  }
  for (const [level, group] of groups.entries()) {
    const width = Math.min(level ? 24 : 16, (level ? 2.8 : 1.4) + scale * (level ? 16 : 9))
    ctx.beginPath()
    for (const seg of group) {
      if (scale < 0.025) {
        const a = rows[seg.a],
          b = rows[seg.b]
        ctx.moveTo(a[0], a[1])
        ctx.lineTo(b[0], b[1])
      } else line(seg.pts)
    }
    ink(level ? '#e2c485' : '#cad5d6', width + 1.5)
    ink(level ? '#ffe3a0' : '#ffffff', width)
  }
  if (track.length > 1) {
    ctx.beginPath()
    line(track)
    ink('#ffffff', 11)
    ink(active ? '#a2b6c5' : '#194fae', 8)
    if (active) {
      const a = track[cursor],
        b = track[cursor + 1]
      ctx.beginPath()
      if (b) {
        const f = (travel - progress[cursor]) / (progress[cursor + 1] - progress[cursor] || 1)
        ctx.moveTo(a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))
        for (let i = cursor + 1; i < track.length; i++) ctx.lineTo(track[i][0], track[i][1])
      }
      ink('#0054c8', 9)
    }
    ink(active ? '#2497ff' : '#388cff', 5)
  }
  ctx.restore()
  const labels = []
  if (scale > 0.13)
    for (const [name, x, y] of stops) {
      const [u, v] = screen([x, y])
      if (u < 0 || u > w || v < 0 || v > h || labels.some(([a, b]) => Math.hypot(u - a, v - b) < 28))
        continue
      if (fix && dist([u, v], screen(fix)) < 36) continue
      labels.push([u, v])
      ctx.save()
      ctx.translate(u, v)
      ctx.fillStyle = name.includes('加油') ? '#137d82' : '#537bb5'
      ctx.beginPath()
      ctx.arc(0, 0, 11, 0, Math.PI * 2)
      ctx.fill()
      ctx.fillStyle = 'white'
      ctx.font = 'bold 12px system-ui'
      ctx.textAlign = 'center'
      ctx.fillText(name.includes('加油') ? '油' : name.includes('停车') ? 'P' : name[0], 0, 4)
      ctx.restore()
    }
  for (const [name, x, y] of cities) {
    const [u, v] = screen([x, y])
    if (
      u < 15 ||
      u > w - 15 ||
      v < 0 ||
      v > h ||
      labels.some(([a, b]) => Math.abs(u - a) < 85 && Math.abs(v - b) < 40)
    )
      continue
    if (fix && dist([u, v], screen(fix)) < 35) continue
    labels.push([u, v])
    ctx.save()
    ctx.translate(u, v)
    ctx.font = 'bold 14px system-ui'
    ctx.textAlign = 'center'
    ctx.lineWidth = 4
    ctx.lineJoin = 'round'
    ctx.strokeStyle = 'white'
    ctx.strokeText(name, 0, -12)
    ctx.fillStyle = '#465d69'
    ctx.fillText(name, 0, -12)
    ctx.beginPath()
    ctx.arc(0, 0, 3, 0, 7)
    ctx.fill()
    ctx.restore()
  }
  if (track.length) {
    for (const [p, color, label] of [
      [track[0], '#00997a', '起'],
      [track.at(-1), '#eb4e45', '终'],
    ]) {
      if (fix && label === '起') continue
      ctx.save()
      ctx.translate(...screen(p))
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.arc(0, -16, 13, 0.85, Math.PI - 0.85, true)
      ctx.lineTo(0, 1)
      ctx.closePath()
      ctx.lineWidth = 2
      ctx.strokeStyle = '#fff'
      ctx.stroke()
      ctx.fill()
      ctx.font = 'bold 13px system-ui'
      ctx.textAlign = 'center'
      ctx.fillStyle = '#fff'
      ctx.fillText(label, 0, -11)
      ctx.restore()
    }
  }
  if (fix) {
    ctx.save()
    ctx.translate(...screen(fix))
    ctx.rotate(fix[2] + angle)
    ctx.fillStyle = '#2588ff30'
    ctx.beginPath()
    ctx.arc(0, 0, 31, 0, Math.PI * 2)
    ctx.fill()
    ctx.beginPath()
    ctx.moveTo(0, -23)
    ctx.lineTo(16, 16)
    ctx.lineTo(0, 10)
    ctx.lineTo(-16, 16)
    ctx.closePath()
    ctx.lineJoin = 'round'
    ctx.lineWidth = 6
    ctx.strokeStyle = 'white'
    ctx.stroke()
    ctx.fillStyle = '#1267fc'
    ctx.fill()
    ctx.restore()
  }
}
function update(value, connected) {
  const changed = !!fix !== !!value || online !== connected
  if (fix && !value) {
    active = false
    resetPath()
    notice = ''
    if (goal) notice = '定位中断，等待恢复'
  }
  online = connected
  fix = value
  if (changed && fix) {
    if (goal) {
      plan()
      overview()
    } else if (follow) scale = 0.78
  }
  if (active) advance()
  if (changed || fix || active) render()
  else ui()
}
async function poll() {
  let value
  try {
    value = await request('/fix', 800)
  } catch {
    update(null, false)
    setTimeout(poll, 1400)
    return
  }
  update(value, true)
  setTimeout(poll, fix ? 100 : 500)
}
function results() {
  const normalize = (s) =>
    s
      .toLowerCase()
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
  const query = normalize($('input').value.trim())
  const matches =
    query === '服务区'
      ? [...stops]
      : (query ? cities.concat(stops) : cities).filter((c) => normalize(c[0] + ' ' + c[3]).includes(query))
  matches.sort((a, b) => dist(a.slice(1), fix || center) - dist(b.slice(1), fix || center))
  $('#caption').textContent = !matches.length
    ? '未找到地点'
    : matches.length > 100
      ? '最近 100 个地点 · 按直线距离排序'
      : query
        ? matches.length + ' 个结果'
        : '附近城市 · 按直线距离排序'
  $('#results').replaceChildren()
  for (const city of matches.slice(0, 100)) {
    const option = document.createElement('button'),
      name = document.createElement('small')
    option.textContent = city[0]
    name.textContent = city[3] || '直线 ' + metric(dist(city.slice(1), fix || center))
    option.append(name)
    option.onclick = () => selectGoal(city)
    $('#results').append(option)
  }
  $('#results').scrollTop = 0
}
$('#search').onclick = () => {
  $('input').value = ''
  results()
  dialog.showModal()
  $('input').focus()
}
$('input').oninput = results
$('input').onkeydown = (e) => {
  if (e.key === 'Enter' && !e.isComposing) $('#results button')?.click()
}
$('#cancel').onclick = () => dialog.close()
$('#end').onclick = endRoute
$('#go').onclick = () => {
  if (active) {
    if (follow) overview()
    else locate()
  } else begin()
}
function locate() {
  if (!fix) {
    toast('等待游戏进入前台驾驶')
    return
  }
  follow = true
  scale = 0.84
  render()
}
function zoom(f) {
  scale = Math.min(4, Math.max(0.001, scale * f))
  render()
}
$('#plus').onclick = () => zoom(1.6)
$('#minus').onclick = () => zoom(1 / 1.6)
$('#compass').onclick = () => {
  if (!fix) {
    toast('当前为正北朝上')
    return
  }
  rotate = !rotate
  follow = true
  render()
  toast(rotate ? '车头朝上' : '正北朝上')
}
$('#locate').onclick = locate
$('#overview').onclick = overview
const touches = new Map()
let hold
canvas.oncontextmenu = (e) => e.preventDefault()
canvas.onpointerdown = (e) => {
  canvas.setPointerCapture(e.pointerId)
  touches.set(e.pointerId, [e.clientX, e.clientY])
  clearTimeout(hold)
  if (active || !center || touches.size !== 1) return
  const [ox, oy] = origin(),
    dx = (e.clientX - ox) / scale,
    dy = (e.clientY - oy) / scale
  const pos = [
    center[0] + dx * Math.cos(angle) + dy * Math.sin(angle),
    center[1] - dx * Math.sin(angle) + dy * Math.cos(angle),
  ]
  hold = setTimeout(() => {
    const id = nearest(pos, Math.min(300, 60 / scale + 100))
    if (id === -1) {
      toast('附近没有可选道路')
      return
    }
    selectGoal(['地图选点', rows[id][0], rows[id][1], '', id])
  }, 600)
}
canvas.onpointerup = canvas.onpointercancel = (e) => {
  clearTimeout(hold)
  touches.delete(e.pointerId)
}
canvas.onpointermove = (e) => {
  const old = touches.get(e.pointerId),
    p = [e.clientX, e.clientY]
  if (!old || !center) return
  clearTimeout(hold)
  touches.set(e.pointerId, p)
  follow = false
  if (touches.size === 2) {
    const other = [...touches.values()].find((a) => a !== p)
    zoom(dist(p, other) / Math.max(1, dist(old, other)))
  } else {
    center = [center[0] - (p[0] - old[0]) / scale, center[1] - (p[1] - old[1]) / scale]
    render()
  }
}
canvas.onwheel = (e) => zoom(e.deltaY < 0 ? 1.2 : 1 / 1.2)
window.onresize = () => {
  if (track.length && !follow) overview()
  else render()
}
async function init() {
  let extra
  ;[version, cities, rows, extra] = await request('/map', 30000)
  if (!extra) {
    $('#title').textContent = '请在电脑重建导航地图'
    $('#status').textContent = '当前地图版本不支持车道提示'
    return
  }
  for (const c of cities) {
    c.push(c[0])
    c[0] = cn[c[0]] || c[0]
  }
  home = (cities.find((c) => c[3] === 'Berlin') || cities[0]).slice(1, 3)
  center = home.slice()
  prepare(extra)
  $('#search').disabled = false
  render()
  poll()
}
init().catch(() => {
  $('#title').textContent = '地图加载失败'
  $('#status').textContent = '请确认同一局域网并重新扫码'
})
