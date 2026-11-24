// Dev server + a small API that reads the fill outputs directly from
// ../metaoblom_driven/fill (out_*.jsonl + matching batch_*.json) and
// stores review verdicts in ./verdicts.json.
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const FILL_DIR = path.resolve(HERE, '../metaoblom_driven/fill')
const VERDICTS = path.resolve(HERE, 'verdicts.json')

function loadRows() {
  const rows = []
  const outs = fs.readdirSync(FILL_DIR).filter(f => /^out_.*\.jsonl$/.test(f)).sort()
  for (const f of outs) {
    const tag = f.slice('out_'.length, -'.jsonl'.length)
    const batchFile = path.join(FILL_DIR, `batch_${tag}.json`)
    const batch = fs.existsSync(batchFile) ? JSON.parse(fs.readFileSync(batchFile, 'utf8')) : []
    const byStudy = Object.fromEntries(batch.map(b => [b.study, b]))
    fs.readFileSync(path.join(FILL_DIR, f), 'utf8').split('\n').forEach((line, i) => {
      if (!line.trim()) return
      let r
      try { r = JSON.parse(line) } catch { return }
      const b = byStudy[r.study] || {}
      const papers = [
        ...(b.papers || []).map(p => ({ path: p, label: path.basename(p, '.md'), kind: 'study' })),
        ...(b.protocol_papers || []).map(p => ({ path: p.path, label: p.reference, kind: 'protocol' })),
      ]
      rows.push({
        id: `${f}:${i + 1}`,
        file: f,
        line: i + 1,
        ...r,
        papers,
        current: b.current?.[r.field] ?? null,
        body_parts: b.body_parts ?? null,
        organism: b.organism ?? null,
      })
    })
  }
  return rows
}

function readVerdicts() {
  try { return JSON.parse(fs.readFileSync(VERDICTS, 'utf8')) } catch { return {} }
}

function send(res, code, body, type = 'application/json') {
  res.statusCode = code
  res.setHeader('Content-Type', `${type}; charset=utf-8`)
  res.end(typeof body === 'string' ? body : JSON.stringify(body))
}

function api() {
  let allowed = new Set()
  return {
    name: 'evidence-api',
    configureServer(server) {
      server.middlewares.use('/api', (req, res) => {
        const url = new URL(req.url, 'http://x')
        try {
          if (url.pathname === '/rows') {
            const rows = loadRows()
            allowed = new Set(rows.flatMap(r => r.papers.map(p => p.path)))
            return send(res, 200, rows)
          }
          if (url.pathname === '/paper') {
            const p = url.searchParams.get('path')
            if (!allowed.has(p)) return send(res, 403, 'path not referenced by any batch', 'text/plain')
            if (!fs.existsSync(p)) return send(res, 404, `missing file: ${p}`, 'text/plain')
            return send(res, 200, fs.readFileSync(p, 'utf8'), 'text/plain')
          }
          if (url.pathname === '/verdicts' && req.method === 'GET') {
            return send(res, 200, readVerdicts())
          }
          if (url.pathname === '/verdicts' && req.method === 'POST') {
            let body = ''
            req.on('data', c => { body += c })
            req.on('end', () => {
              const { id, entry } = JSON.parse(body)
              const all = readVerdicts()
              if (entry) all[id] = { ...entry, updated: new Date().toISOString() }
              else delete all[id]
              fs.writeFileSync(VERDICTS, JSON.stringify(all, null, 1))
              send(res, 200, { ok: true })
            })
            return
          }
          send(res, 404, 'unknown endpoint', 'text/plain')
        } catch (e) {
          send(res, 500, String(e?.stack || e), 'text/plain')
        }
      })
    },
  }
}

export default defineConfig({ plugins: [vue(), api()] })
