'use strict'

// Map labels stay upright in screen space. Icon paths use a 24 × 24 view box.
const categories = {
  landmark: ['地标', '#24845d', 'M3 9 12 3 21 9ZM6 12V18M12 12V18M18 12V18M3 21H21'],
  viewpoint: ['观景点', '#24845d', 'M3 8H7L9 5H15L17 8H21V20H3ZM16 14A4 4 0 1 1 8 14 4 4 0 1 1 16 14'],
  company: ['货场', '#8460b3', 'M3 20V9L12 4 21 9V20H3ZM7 20V12H17V20M7 16H17'],
  gas: ['加油站', '#088783', 'M4 21V4H14V21M4 12H14M2 21H16M14 14Q17 14 17 17T21 17V9L18 6'],
  parking: ['停车区', '#357bcc', 'M9 20V5H14A5 5 0 0 1 14 15H9'],
  service: ['维修站', '#cd721d', 'M4 18 11 11A6 6 0 0 1 17 3L14 7 17 10 21 7A6 6 0 0 1 13 14L6 21Z'],
  dealer: ['经销商', '#bf641f', 'M3 17V6H14V17H9M14 9H18L21 13V17H19M9 18A2 2 0 1 1 5 18 2 2 0 1 1 9 18M19 18A2 2 0 1 1 15 18 2 2 0 1 1 19 18'],
  garage: ['车库', '#476bb4', 'M3 20V9L12 4 21 9V20M7 20V12H17V20M7 16H17'],
  jobs: ['招聘中心', '#775cbb', 'M16 8A4 4 0 1 1 8 8 4 4 0 1 1 16 8M4 20Q5 15 12 15T20 20'],
  ferry: ['渡口', '#2479ae', 'M6 11V6H18V11M12 6V3M6 17 3 13 12 10 21 13 18 17M3 20Q6 17 9 20T15 20T21 20'],
  train: ['列车站', '#2479ae', 'M5 5Q5 3 12 3T19 5V17H5ZM5 11H19M8 17 5 21M16 17 19 21'],
  toll: ['收费站', '#287789', 'M3 6H21M6 6V20M18 6V20M10 6V12H14V6M12 16V20'],
  border: ['边境检查站', '#687b94', 'M5 20V7M5 10 20 4 21 8 6 14M14 18H21'],
  weigh: ['称重站', '#687b94', 'M4 20 7 9H17L20 20ZM15 6A3 3 0 1 1 9 6 3 3 0 1 1 15 6'],
  junction: ['互通标牌', '#427ba3', 'M9 21V3M5 7 9 3 13 7M9 17 20 8M15 8H20V13'],
  city: ['城市'],
  road: ['道路编号'],
  country: ['国家'],
}
const facilityTypes = {
  dealer_ico: 'dealer', service_ico: 'service', garage_large_ico: 'garage',
  gas_ico: 'gas', parking_ico: 'parking', recruitment_ico: 'jobs', weigh_station_ico: 'weigh',
}
const iconPaths = new Map()
for (const [kind, [, , path]] of Object.entries(categories)) {
  if (path) iconPaths.set(kind, new Path2D(path))
}
function normalized(s) {
  return s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim()
}
function categoryName(kind) {
  return categories[kind][0]
}

class AtlasLabels {
  constructor(extra, cities, rows) {
    this.hits = []
    this.points = []
    this.blocks = new Map()
    this.areas = []
    const data = extra.labels
    for (const rect of data?.buildings || []) {
      const cell = Math.floor(rect[0] / 500) * 10000 + Math.floor(rect[1] / 500)
      if (!this.blocks.has(cell)) this.blocks.set(cell, [])
      this.blocks.get(cell).push(rect)
    }
    const add = (kind, name, x, y, original, id, info = '', priority = 0, tags = '') => {
      const title = original && original !== name ? original : ''
      const search = normalized([name, title, info, categoryName(kind), tags].join(' '))
      this.points.push({ kind, name, x, y, title, id, info, priority, search })
    }
    cities.forEach(([name, x, y, original], i) => {
      const [, country, population, areas] = data?.cities[i] || []
      for (const [l, t, w, h] of areas || [])
        this.areas.push({ l, t, r: l + w, b: t + h, city: name, country })
      add('city', name, x, y, original, null, country, 80 + Math.log10(population || 1), cn[original] || '')
    })
    for (const [name, x, y, original] of data?.countries || []) add('country', name, x, y, original, null, '', 100)
    const ranks = { landmark: 71, viewpoint: 61, road: 60, ferry: 65, train: 64, company: 38, junction: 35 }
    const aliases = { company: '公司 物流', ferry: '港口 码头', train: '火车', landmark: '景点', viewpoint: '景点' }
    for (const [kind, x, y, name, zh, id, town] of data?.marks || []) {
      if (!Object.hasOwn(categories, kind)) continue
      const city = cities[town]
      const port = kind === 'ferry' || kind === 'train'
      const label = (zh || name) + (port ? categoryName(kind) : '')
      add(kind, label, x, y, name, id, city?.[0] || this.district(x, y)?.city, ranks[kind] || 40,
          (aliases[kind] || '') + ' ' + (city?.[3] || ''))
    }
    for (const [id, icons, brand, connected] of extra.stops) {
      const types = Object.keys(facilityTypes).filter((k) => icons.includes(k)).map((k) => facilityTypes[k])
      if (!types.length) continue
      const name = (brand ? brand + ' ' : '') + types.map(categoryName).join(' · ')
      const [x, y] = rows[id]
      add(types[0], name, x, y, '', id, connected === false ? '孤立路网' : this.district(x, y)?.city,
          connected === false ? -1 : types[0] === 'parking' ? 16 : 48, '服务区')
    }
    this.points.sort((a, b) => b.priority - a.priority)
  }

  district(x, y) {
    return this.areas.find((a) => a.l <= x && x <= a.r && a.t <= y && y <= a.b)
  }

  buildings(ctx, center, radius, scale) {
    if (scale < 0.17) return
    const [x, y] = center, span = radius + 120
    ctx.beginPath()
    for (let a = Math.floor((x - span) / 500); a <= Math.floor((x + span) / 500); a++) {
      for (let b = Math.floor((y - span) / 500); b <= Math.floor((y + span) / 500); b++) {
        const block = this.blocks.get(a * 10000 + b)
        if (!block) continue
        for (const [cx, cy, w, h, r] of block) {
          if (Math.abs(x - cx) > span || Math.abs(y - cy) > span || Math.max(w, h) * scale < 3) continue
          ctx.save()
          ctx.translate(cx, cy)
          ctx.rotate(r)
          ctx.rect(-w / 2, -h / 2, w, h)
          ctx.restore()
        }
      }
    }
    ctx.fillStyle = '#d8dfe7'
    ctx.fill()
    ctx.lineWidth = 0.75 / scale
    ctx.strokeStyle = '#c9d2dd'
    ctx.stroke()
  }

  pick(x, y) {
    return this.hits.find(({ box: [l, t, r, b] }) => l <= x && x <= r && t <= y && y <= b)?.point
  }

  paint(ctx, screen, scale, center, radius, selected, blocked) {
    this.hits = []
    const w = innerWidth, h = innerHeight
    const clear = ([l, t, r, b]) => l > 4 && t > 4 && r < w - 4 && b < h - 4 &&
      !blocked.some(([a, f, c, d]) => a < r + 4 && c > l - 4 && f < b + 4 && d > t - 4)
    const save = (point, box) => {
      if (!clear(box)) return false
      blocked.push(box)
      this.hits.push({ point, box })
      return true
    }
    const text = (value, x, y, color) => {
      ctx.strokeStyle = 'rgba(255,255,255,.96)'
      ctx.lineWidth = 3.5
      ctx.strokeText(value, x, y)
      ctx.fillStyle = color
      ctx.fillText(value, x, y)
    }
    const circle = (x, y, r, color) => {
      ctx.beginPath()
      ctx.arc(x, y, r, 0, 2 * Math.PI)
      ctx.fillStyle = color
      ctx.fill()
      ctx.strokeStyle = 'white'
      ctx.lineWidth = 2
      ctx.stroke()
    }
    ctx.save()
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.lineJoin = ctx.lineCap = 'round'
    if (selected) {
      const [u, v] = screen([selected.x, selected.y])
      ctx.font = '700 15px system-ui'
      const half = ctx.measureText(selected.name).width / 2 + 4
      if (clear([u - half, v - 45, u + half, v - 23])) {
        text(selected.name, u, v - 34, '#1157ad')
        blocked.push([u - half, v - 45, u + half, v - 23])
      }
      circle(u, v, 17, '#146bf2')
      circle(u, v, 6, 'white')
      blocked.push([u - 19, v - 19, u + 19, v + 19])
    }
    const shields = new Map()
    const thresholds = {
      city: 0, road: 0.008, landmark: 0.021, viewpoint: 0.035, ferry: 0.012, train: 0.02,
      toll: 0.048, border: 0.032, junction: 0.095, gas: 0.061, company: 0.084, parking: 0.13,
    }
    const minCity = scale < 0.003 ? 86.1 : scale < 0.0075 ? 85.55 : 0
    for (const point of this.points) {
      const { x, y, kind, name, priority } = point
      if (point === selected || Math.abs(x - center[0]) > radius || Math.abs(y - center[1]) > radius) continue
      if (kind === 'country' ? scale > 0.007 : scale < (thresholds[kind] ?? 0.085)) continue
      if (priority < 0 || (kind === 'city' && priority < minCity)) continue
      const [u, v] = screen([x, y])
      if (u < 0 || u > w || v < 0 || v > h) continue
      if (kind === 'city' || kind === 'country') {
        const country = kind === 'country'
        const size = country ? 18 : scale > 0.02 ? 17 : priority >= 85.7 ? 15 : 13
        ctx.font = '700 ' + size + 'px system-ui'
        const half = ctx.measureText(name).width / 2 + 4
        // Keep a city name legible even if the location dot covers its centre.
        for (const dy of country ? [0] : scale < 0.008 ? [-14, 14] : [-20, 21, -50, 51]) {
          const cy = v + dy
          if (!save(point, [u - half, cy - 11, u + half, cy + 11])) continue
          text(name, u, cy, country ? '#786e86' : '#334b62')
          if (!country && clear([u - 3, v - 3, u + 3, v + 3])) {
            circle(u, v, 4, '#526984')
            blocked.push([u - 4, v - 4, u + 4, v + 4])
          }
          break
        }
        continue
      }
      if (kind === 'road') {
        const prior = shields.get(name) || []
        if (prior.some(([a, b]) => Math.hypot(u - a, v - b) < 145)) continue
        ctx.font = '700 12px system-ui'
        const half = Math.max(14, Math.ceil(ctx.measureText(name).width / 2) + 6)
        if (!save(point, [u - half, v - 10, u + half, v + 10])) continue
        prior.push([u, v])
        shields.set(name, prior)
        ctx.beginPath()
        ctx.roundRect(u - half, v - 9.5, half * 2, 19, 4)
        ctx.fillStyle = name.startsWith('E') ? '#187b58' : '#316faf'
        ctx.fill()
        ctx.strokeStyle = '#fff'
        ctx.lineWidth = 1.5
        ctx.stroke()
        ctx.fillStyle = '#fff'
        ctx.fillText(name, u, v + 0.5)
        continue
      }
      const icon = iconPaths.get(kind)
      if (!icon || !save(point, [u - 12, v - 12, u + 12, v + 12])) continue
      const color = categories[kind][1]
      circle(u, v, 11, color)
      ctx.save()
      ctx.translate(u - 8, v - 8)
      ctx.scale(2 / 3, 2 / 3)
      ctx.lineWidth = 2.3
      ctx.strokeStyle = 'white'
      ctx.stroke(icon)
      ctx.restore()
      if (scale < (priority >= 61 ? 0.028 : kind === 'company' ? 0.115 : 0.155)) continue
      ctx.font = '600 13px system-ui'
      let title = name.split(' · ')[0]
      if (kind === 'junction') title = name + ' 互通'
      if (title.length > 21) title = title.slice(0, 20) + '…'
      const half = Math.ceil(ctx.measureText(title).width / 2)
      for (const [tx, ty] of [[u + 19 + half, v], [u - 19 - half, v], [u, v + 28], [u, v - 28]]) {
        if (!save(point, [tx - half, ty - 10, tx + half, ty + 10])) continue
        text(title, tx, ty, color)
        break
      }
    }
    ctx.restore()
  }
}
