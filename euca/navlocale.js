// Run through stdin from the pinned map parser's workspace, never in the browser.
import { readFileSync, writeFileSync, renameSync } from 'node:fs'
import { join } from 'node:path'
import { ScsArchive } from './packages/clis/parser/game-files/scs-archive.ts'
import { convertSiiToJson } from './packages/clis/parser/game-files/convert-sii-to-json.ts'
import { LocalizationSiiSchema } from './packages/clis/parser/game-files/sii-schemas.ts'

const [game, folder] = process.argv.slice(2)
const read = (part) => JSON.parse(readFileSync(join(folder, 'europe-' + part + '.json'), 'utf8'))
const sources = new Set(['local.sii', 'local.override.sii', 'localization.sui', 'photoalbum.sui'])

function locale(entries, lang) {
  const strings = new Map()
  const dir = 'locale/' + lang
  for (const file of entries.directories.get(dir)?.files ?? []) {
    if (!sources.has(file)) continue
    const data = convertSiiToJson(dir + '/' + file, entries, LocalizationSiiSchema)
    const { key = [], val = [] } = data.localizationDb['.localization']
    if (key.length !== val.length) throw new Error('Incomplete locale data')
    key.forEach((k, i) => strings.set(k, val[i]))
  }
  return strings
}

// The parser resolves keys to English before writing its JSON. Retain only
// geographical names in this map, never the rest of the game's text database.
const labels = new Set()
for (const part of ['cities', 'countries', 'ferries']) {
  for (const item of read(part)) labels.add(item.name)
}
for (const poi of read('pois')) {
  if (!poi.secret && ['landmark', 'viewpoint', 'ferry', 'train'].includes(poi.type)) labels.add(poi.label)
}
for (const place of read('mileageTargets')) {
  if (Number.isFinite(place.x) && Number.isFinite(place.y)) labels.add(place.defaultName)
}

const archive = new ScsArchive(join(game, 'locale.scs'), 'locale.scs')
try {
  const entries = archive.parseEntries()
  const en = locale(entries, 'en_us')
  const zh = locale(entries, 'zh_cn')
  if (!en.size || !zh.size) throw new Error('Missing geographic translations')
  const names = new Map()
  for (const [key, label] of en) {
    if (!label || !labels.has(label)) continue
    const text = zh.get(key)?.trim()
    if (!text) continue
    // An English label shared by different translations is ambiguous.
    names.set(label, names.has(label) && names.get(label) !== text ? null : text)
  }
  const pairs = [...names].filter(([, text]) =>
    text && text.length <= 100 && /\p{Script=Han}/u.test(text) && !/[<>$@%\p{Cc}]/u.test(text))
  const temp = join(folder, 'europe-zh.tmp')
  writeFileSync(temp, JSON.stringify(Object.fromEntries(pairs)), { flag: 'wx' })
  renameSync(temp, join(folder, 'europe-zh.json'))
} finally {
  archive.dispose()
}
