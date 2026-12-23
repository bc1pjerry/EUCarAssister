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
const $ = (s) => document.querySelector(s)
const canvas = $('canvas'),
  ctx = canvas.getContext('2d'),
  dialog = $('dialog')
const token = location.hash.slice(1)
async function request(path, ms) {
  const control = new AbortController(),
    timer = setTimeout(() => control.abort(), ms)
  try {
    const headers = { Authorization: 'Bearer ' + token }
    if (path === '/fix' && gameRoute?.window) headers['X-EuroGo-Segment'] = gameRoute.window.revision
    const res = await fetch(path, { headers, signal: control.signal, cache: 'no-store' })
    if (!res.ok) throw Error(res.status)
    return await res.json()
  } finally {
    clearTimeout(timer)
  }
}
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1])
const key = (a, b) => a * rows.length + b
const browseScale = 0.09
const metric = (d) => (d < 1000 ? Math.round(d) + ' 米' : (d / 1000).toFixed(1) + ' 公里')
const paths = new Map(),
  turns = new Map(),
  grid = new Map(),
  ferries = new Set(),
  segments = [],
  polygons = []
let atlas, selected, savedView, gameRoute

new ResizeObserver(([entry]) => {
  $('main').style.setProperty('--shelf', Math.ceil(entry.contentRect.height) + 'px')
  if (atlas) render()
}).observe($('#bottom'))

function showPlace(point) {
  if (dialog.open) dialog.close()
  if (!selected) savedView = { center: center.slice(), follow, scale }
  selected = point
  follow = false
  center = [point.x, point.y]
  scale = { country: 0.007, city: 0.085, road: 0.17, junction: 0.25 }[point.kind] ?? 0.42
  const info = [categoryName(point.kind), point.info, point.title]
  $('#place-name').textContent = point.name
  $('#place-info').textContent = info.filter(Boolean).join(' · ')
  render()
}

function dismissPlace() {
  if (!selected) return
  center = savedView.center
  follow = savedView.follow
  scale = savedView.scale
  selected = savedView = null
  render()
}
$('#dismiss').onclick = dismissPlace

function paintLabels(screen, radius) {
  const blocked = []
  for (const selector of ['#top', '#bottom', 'aside']) {
    const { left, top, right, bottom } = $(selector).getBoundingClientRect()
    blocked.push([left, top, right, bottom])
  }
  function reserve(p, r) {
    const [u, v] = screen(p)
    blocked.push([u - r, v - r, u + r, v + r])
  }
  if (fix) reserve(fix, 32)
  else if (!selected) reserve(center, 10)
  for (const { points: track } of gameRoute.parts) {
    // Protect the blue route from text and icons. Reject off-screen spans before
    // sampling so a long trip does not populate the label grid for the whole map.
    let [x, y] = screen(track[0]), lastX = -20, lastY = -20
    for (let i = 1; i < track.length; i++) {
      const [u, v] = screen(track[i])
      if (Math.min(x, u) <= innerWidth && Math.max(x, u) >= 0 &&
          Math.min(y, v) <= innerHeight && Math.max(y, v) >= 0) {
        const steps = Math.ceil(Math.hypot(u - x, v - y) / 10)
        for (let j = 0; j < steps; j++) {
          const a = x + (u - x) * j / steps, b = y + (v - y) * j / steps
          if (a < 0 || a > innerWidth || b < 0 || b > innerHeight) continue
          if (Math.abs(a - lastX) < 5 && Math.abs(b - lastY) < 5) continue
          blocked.push([a - 5, b - 5, a + 5, b + 5])
          lastX = a
          lastY = b
        }
      }
      x = u
      y = v
    }
  }
  atlas.paint(ctx, screen, scale, center, radius, selected, blocked)
}

let rows,
  cities,
  center,
  fix = null,
  online = false,
  follow = true,
  rotate = true,
  scale = browseScale,
  angle = 0
let msgTimer, scheduled = false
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
function addLine(a, b, major, pts, road, directed = false) {
  const line = { a, b, major, pts, road, ...bounds(pts) }
  const id = key(a, b)
  // All branches belong on the base map. Two distinct paths with the same
  // directed UIDs cannot be distinguished by a GPS node pair alone.
  paths.set(id, directed && paths.has(id) ? null : line)
  if (!directed) paths.set(key(b, a), line)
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
  gameRoute = new GameRoute(rows, paths, turns, ferries)
  atlas = new AtlasLabels(extra, cities, rows)
  for (const kind of ['地标', '观景点', '货场', '加油站', '停车区', '维修站', '车库', '经销商',
    '招聘中心', '渡口', '列车站', '收费站', '称重站', '道路编号', '互通标牌', '国家']) {
    if (!atlas.points.some((p) => p.search.includes(kind))) continue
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
  for (const [a, b, degrees, count, mask] of extra.turns) {
    const id = key(a, b)
    // Ambiguous junction metadata cannot confirm a maneuver or lane choice.
    turns.set(id, turns.has(id) ? null : { degrees, count, mask })
  }
  for (const [a, b] of extra.ferries) ferries.add(key(a, b))
  for (const [kind, ...pts] of extra.areas) polygons.push({ kind, pts, ...bounds(pts) })
  for (const curve of extra.curves) {
    const [a, b] = curve, start = rows[a]
    const pts = [start]
    for (let j = 2; j < curve.length; j += 2)
      pts.push([start[0] + curve[j] / 10, start[1] + curve[j + 1] / 10])
    pts.push(rows[b])
    addLine(a, b, Number(majorNodes.has(a) && majorNodes.has(b)), pts, false, true)
  }
  rows.forEach((a, i) => {
    for (const links of [a[3], a[4]])
      for (let j = 0; j < links.length; j += 2) {
        const n = links[j] >> 1,
          b = rows[n],
          id = key(i, n)
        if (paths.has(id) || ferries.has(id) || dist(a, b) > 2500) continue
        // A short facility link can run opposite a recorded prefab branch.
        addLine(i, n, Number(majorNodes.has(i) && majorNodes.has(n)), [a, b], false, paths.has(key(n, i)))
      }
  })
}
function project(p, a, b) {
  const dx = b[0] - a[0],
    dy = b[1] - a[1]
  const f = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)
  // A clamped endpoint could place a truck in an unknown gap on the next road.
  if (!(f >= 0 && f <= 1)) return null
  const foot = [a[0] + f * dx, a[1] + f * dy]
  return { foot, d: dist(p, foot), f, alignment: Math.cos(Math.atan2(dx, -dy) - p[2]) }
}
const arrows = {
  straight: 'M24 43V6M10 20 24 6 38 20',
  right: 'M10 43V25Q10 16 19 16H42M30 4 42 16 30 28',
  left: 'M38 43V25Q38 16 29 16H6M18 4 6 16 18 28',
  slight: 'M11 43V30L35 6M17 6H35V24',
  bear: 'M37 43V30L13 6M31 6H13V24',
  uturn: 'M36 43V18A12 12 0 0 0 12 18V33M3 24 12 33 21 24',
}
function guidance(active) {
  const hint = active && gameRoute.hint, lanes = $('#lanes')
  $('#guide').hidden = !hint
  lanes.hidden = !hint || !hint.count || hint.d >= 450 || hint.d <= 3
  if (lanes.hidden && lanes.dataset.key) {
    delete lanes.dataset.key
    lanes.removeAttribute('aria-label')
    lanes.replaceChildren()
  }
  if (!hint) {
    $('#maneuver').removeAttribute('d')
    $('#guide').removeAttribute('aria-label')
    $('#instruction').textContent = $('#turn-distance').textContent = $('#turn-unit').textContent = ''
    return
  }
  const { d, degrees: deg } = hint
  const [action, icon] =
    Math.abs(deg) >= 155
      ? ['掉头', 'uturn']
      : deg >= 42
        ? ['右转', 'right']
        : deg <= -42
          ? ['左转', 'left']
          : deg >= 12
            ? ['向右前方', 'slight']
            : deg <= -12
              ? ['向左前方', 'bear']
              : ['直行', 'straight']
  $('#maneuver').setAttribute('d', arrows[icon])
  $('#instruction').textContent = action
  const [amount, unit] = metric(d).split(' ')
  $('#approach').hidden = d <= 3
  $('#turn-distance').textContent = amount
  $('#turn-unit').textContent = unit + '后'
  $('#guide').setAttribute('aria-label', '预计' + (d > 3 ? amount + unit + '后' : '') + action)
  if (lanes.hidden) return
  const signature = hint.count + ':' + hint.mask + ':' + icon
  if (lanes.dataset.key === signature) return
  lanes.dataset.key = signature
  lanes.replaceChildren()
  const recommended = []
  for (let i = 0; i < hint.count; i++) {
    const lane = document.createElement('span')
    if (hint.mask & (1 << i)) {
      recommended.push(i + 1)
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
      svg.setAttribute('viewBox', '0 0 48 48')
      const path = document.createElementNS(svg.namespaceURI, 'path')
      path.setAttribute('d', arrows[icon])
      svg.append(path)
      lane.append(svg)
    }
    lanes.append(lane)
  }
  lanes.setAttribute('aria-label', '建议从左数第 ' + recommended.join('、') + ' 车道')
}

function tripDuration(seconds) {
  if (!(seconds > 0)) return ''
  const minutes = Math.ceil(seconds / 60)
  const hours = Math.floor(minutes / 60)
  return (hours ? hours + '小时' : '') + (minutes % 60 ? minutes % 60 + '分' : '')
}

function ui() {
  const active = !selected && gameRoute.live
  gameRoute.paintTrace(active)
  guidance(active)
  const banner = !$('#guide').hidden || !$('#game-shape').hidden
  $('#game-panel').hidden = !banner
  $('#top').classList.toggle('compact', active)
  $('#top').classList.toggle('banner', banner)
  $('#place').hidden = !selected
  $('footer').hidden = !!selected
  $('#speed').textContent = fix?.[3] ?? '—'
  $('#limit').textContent = fix?.[4] ?? '—'
  $('#limit').classList.toggle('unknown', !fix?.[4])
  const data = gameRoute.data, job = data?.job
  const duration = active ? tripDuration(data.seconds) : ''
  const distance = active && data.distance > 0 ? metric(data.distance) : ''
  $('#duration').textContent = duration
  $('#distance').textContent = distance
  $('#trip').hidden = !duration && !distance
  const issue = !online ? '连接已中断' : !fix ? '定位不可用' :
    !data ? '插件需更新' : gameRoute.issue()
  const status = $('#status')
  if (status.textContent !== issue) status.textContent = issue
  status.hidden = !issue
  const pickup = job?.loaded === false
  const phase = pickup ? '取货' : job?.loaded ? '送货' : '任务'
  const city = pickup ? job?.sourceCity || job?.sourceCityId : job?.city || job?.cityId
  const company = pickup ? job?.sourceCompany : job?.company
  $('#job').hidden = !job || !!issue
  $('#job').textContent = job ? [phase, city, company].filter(Boolean).join(' · ') : ''
  $('.details').hidden = $('#trip').hidden && $('#job').hidden && status.hidden
  $('footer').classList.toggle('speed-only', $('.details').hidden)
  $('#cross').hidden = !!fix || !!selected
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
  if (!wide && follow && fix && gameRoute.live) {
    const top = $('#top').getBoundingClientRect().bottom
    const bottom = $('#bottom').getBoundingClientRect().top
    // Keep the vehicle steady as the turn and lane panels appear or disappear.
    const margin = Math.min(60, (bottom - top) / 2)
    return [innerWidth / 2, Math.min(bottom - margin, Math.max(top + margin, innerHeight * 0.6))]
  }
  return [
    wide && (selected || (follow && fix)) ? innerWidth * 0.67 : innerWidth / 2,
    innerHeight / 2,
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
  const area = scale >= 0.025 && atlas.district(...center)
  $('#vicinity').textContent = area ? [area.city, area.country].filter(Boolean).join(' · ') : ''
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
  atlas.buildings(ctx, center, radius, scale)
  const groups = [[], []]
  for (const segment of nearby(center, radius)) {
    if (visible(segment)) groups[segment.major].push(segment)
  }
  for (const [level, group] of groups.entries()) {
    const base = (level ? 2.8 : 1.4) * Math.min(1, scale * 120)
    const width = Math.min(level ? 24 : 16, base + scale * (level ? 16 : 9))
    ctx.beginPath()
    for (const seg of group) {
      if (scale < 0.025 && seg.road) {
        const a = rows[seg.a],
          b = rows[seg.b]
        ctx.moveTo(a[0], a[1])
        ctx.lineTo(b[0], b[1])
      } else line(seg.pts)
    }
    ink(level ? '#e2c485' : '#cad5d6', width + Math.min(1.5, scale * 150))
    ink(level ? '#ffe3a0' : '#ffffff', width)
  }
  if (gameRoute.parts.length) {
    ctx.beginPath()
    // line() always starts with moveTo, including after null or unmatched nodes.
    for (const part of gameRoute.parts) line(part.points)
    ink('#ffffff', 11)
    ink('#0054c8', 9)
    ink('#2497ff', 5)
    const passed = gameRoute.position
    if (passed) {
      ctx.beginPath()
      line(passed.part.points.slice(0, passed.i + 1))
      ctx.lineTo(...passed.foot)
      ink('#a2b6c5', 9)
    }
  }
  ctx.restore()
  paintLabels(screen, radius)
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
  if (!connected || !Array.isArray(value) || value.length < 3 ||
      !value.slice(0, 3).every(Number.isFinite)) value = null
  const changed = !!fix !== !!value || online !== connected
  online = connected
  fix = value
  gameRoute.receive(fix?.[5], fix)
  if (changed && fix && !selected && follow) scale = 0.78
  if (changed || fix) render()
  else ui()
}
let pollId = 0
async function poll() {
  const id = ++pollId, sent = Date.now()
  try {
    const value = await request('/fix', 800)
    if (id !== pollId) return
    if (Date.now() - sent > 1000) throw Error('stale fix')
    update(value, true)
  } catch {
    if (id !== pollId) return
    update(null, false)
  }
  setTimeout(poll, !online ? 1400 : fix ? 100 : 500)
}
function results() {
  const query = normalized($('input').value)
  const source = fix || center
  const category = Object.values(categories).some(([term]) => term === query)
  const matches = []
  for (const point of atlas.points) {
    if (!query ? point.kind !== 'city' : !point.search.includes(query)) continue
    const names = [normalized(point.name), normalized(point.title)]
    const exact = names.includes(query) || names[0].startsWith(query + ' ·')
    const rank = !query || category || exact ? 0 : names.some((s) => s.includes(query)) ? 1 : 2
    matches.push({ point, rank, distance: dist([point.x, point.y], source) })
  }
  matches.sort((a, b) => a.rank - b.rank || a.distance - b.distance)
  $('#caption').textContent = !matches.length
    ? '未找到地点'
    : query
      ? matches.length + ' 个结果' + (matches.length > 100 ? ' · 显示前 100 个' : '')
      : '附近城市'
  const list = $('#results')
  list.replaceChildren()
  for (const { point, distance } of matches.slice(0, 100)) {
    const option = document.createElement('button')
    const body = document.createElement('span')
    const subtitle = document.createElement('small')
    const range = document.createElement('small')
    body.textContent = point.name
    subtitle.textContent = [categoryName(point.kind), point.info, point.title].filter(Boolean).join(' · ')
    range.textContent = '直线 ' + metric(distance)
    body.append(subtitle)
    const icon = document.createElement('b')
    icon.className = 'type'
    const [, color, path] = categories[point.kind]
    icon.style.backgroundColor = color || '#3678b9'
    if (path) {
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
      const line = document.createElementNS(svg.namespaceURI, 'path')
      line.setAttribute('d', path)
      svg.setAttribute('viewBox', '0 0 24 24')
      svg.append(line)
      icon.append(svg)
    } else icon.textContent = { city: '城', country: '国', road: '路' }[point.kind]
    icon.setAttribute('aria-hidden', 'true')
    option.append(icon, body, range)
    option.onclick = () => showPlace(point)
    list.append(option)
  }
  list.scrollTop = 0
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
$('#game-shape').onclick = () => {
  const expanded = $('#game-panel').classList.toggle('expanded')
  $('#game-shape').setAttribute('aria-expanded', String(expanded))
  render()
}
function locate() {
  dismissPlace()
  if (!fix) {
    toast('定位不可用')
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
  dismissPlace()
  rotate = !rotate
  follow = true
  render()
  toast(rotate ? '车头朝上' : '正北朝上')
}
$('#locate').onclick = locate
const touches = new Map()
let tap
canvas.oncontextmenu = (e) => e.preventDefault()
canvas.onpointerdown = (e) => {
  canvas.setPointerCapture(e.pointerId)
  touches.set(e.pointerId, [e.clientX, e.clientY])
  tap = center && touches.size === 1 ? [e.clientX, e.clientY] : null
}
canvas.onpointerup = canvas.onpointercancel = (e) => {
  touches.delete(e.pointerId)
  if (tap && e.type === 'pointerup' && dist(tap, [e.clientX, e.clientY]) < 7) {
    const point = atlas.pick(...tap)
    if (point) showPlace(point)
    else dismissPlace()
  }
  tap = null
}
canvas.onpointermove = (e) => {
  const old = touches.get(e.pointerId),
    p = [e.clientX, e.clientY]
  if (!old || !center || (tap && dist(tap, p) < 7)) return
  tap = null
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
window.onresize = render
async function init() {
  let extra
  ;[, cities, rows, extra] = await request('/map', 30000)
  if (!extra?.curves?.length) {
    $('#status').textContent = '地图需更新'
    return
  }
  cities.forEach((c, i) => {
    c.push(c[0])
    c[0] = extra.labels?.cities[i]?.[0] || cn[c[0]] || c[0]
  })
  center = (cities.find((c) => c[3] === 'Berlin') || cities[0]).slice(1, 3)
  prepare(extra)
  $('#search').disabled = false
  render()
  poll()
}
init().catch(() => {
  $('#status').textContent = '地图加载失败'
})
