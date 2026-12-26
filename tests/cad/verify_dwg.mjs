// Optional reference verification. No extractor code, CAD cache or network access.
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Dwg_File_Type, LibreDwg } from '@mlightcad/libredwg-web'

const dir = process.argv[2]
if (!dir) throw Error('Pass the directory containing DS0.dwg, DS1.dwg and DS4.dwg')
const api = await LibreDwg.create(fileURLToPath(new URL('../../node_modules/@mlightcad/libredwg-web/wasm/', import.meta.url)))
const refs = JSON.parse(readFileSync(new URL('./dwg_text.json', import.meta.url), 'utf8'))
for (const [id, ref] of Object.entries(refs.sources)) {
  const bytes = readFileSync(join(dir, id + '.dwg'))
  if (createHash('sha256').update(bytes).digest('hex') !== ref.sha256) throw Error(id + ' source changed')
  const dwg = api.dwg_read_data(bytes, Dwg_File_Type.DWG)
  try {
    const entities = api.convert(dwg).entities
    const text = entities.filter(e => e.type === 'MTEXT').map(e => e.text.trim()).filter(Boolean)
    const expected = refs.common.concat(ref.extra)
    if (text.length !== 62 || JSON.stringify(text.sort()) !== JSON.stringify(expected.sort())) {
      throw Error(id + ' MTEXT differs')
    }
    console.log(id, text.length, 'MTEXT entries verified')
  } finally {
    api.dwg_free(dwg)
  }
}
