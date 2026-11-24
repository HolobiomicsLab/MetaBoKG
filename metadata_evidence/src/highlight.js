// Locate an evidence quote in a paper despite docling artefacts
// ("modi fi ed", doubled spaces, ligatures, hyphen breaks): both strings are
// reduced to lowercase letters+digits (NFKC), matched, then mapped back to
// offsets in the original text.

const KEEP = /[\p{L}\p{N}]/u

export function normMap(s) {
  const chars = []
  const pos = []
  let i = 0
  for (const ch of s) {
    for (let c of ch.normalize('NFKC').toLowerCase()) {
      if (c === 'μ') c = 'u' // µL / μL / uL are used interchangeably
      if (KEEP.test(c)) { chars.push(c); pos.push(i) }
    }
    i += ch.length
  }
  return { norm: chars.join(''), pos, len: s.length }
}

const norm = s => normMap(s).norm
const MIN_PART = 12

function range(nm, start, n) {
  return [nm.pos[start], nm.pos[start + n - 1] + 1]
}

// Longest prefix (or suffix) of `q` found in the paper, by binary search
// (if a prefix of length L occurs, every shorter prefix does too).
function longest(nm, q, fromEnd) {
  let lo = 0, hi = q.length, best = null
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2)
    const sub = fromEnd ? q.slice(q.length - mid) : q.slice(0, mid)
    const at = nm.norm.indexOf(sub)
    if (at >= 0) { lo = mid; best = [at, mid] } else hi = mid - 1
  }
  return best
}

// -> { status: 'exact' | 'partial' | 'missing' | 'none', ranges: [[a,b]], coverage }
export function findEvidence(nm, evidence) {
  if (!evidence || /^not stated$/i.test(evidence.trim())) return { status: 'none', ranges: [], coverage: 0 }
  const parts = evidence.split(/\[\s*(?:\.\.\.|…)\s*\]|\.\.\.|…/).map(norm).filter(p => p.length >= MIN_PART)
  if (!parts.length) parts.push(norm(evidence))
  const ranges = []
  let total = 0, found = 0, allExact = true
  for (const q of parts) {
    total += q.length
    const at = nm.norm.indexOf(q)
    if (at >= 0) { ranges.push(range(nm, at, q.length)); found += q.length; continue }
    allExact = false
    const pre = longest(nm, q, false)
    const suf = longest(nm, q, true)
    for (const m of [pre, suf]) {
      if (m && m[1] >= Math.min(20, q.length)) { ranges.push(range(nm, m[0], m[1])); found += m[1] }
    }
  }
  const coverage = total ? Math.min(1, found / total) : 0
  const status = allExact && ranges.length ? 'exact' : ranges.length ? 'partial' : 'missing'
  return { status, ranges: merge(ranges), coverage }
}

function merge(ranges) {
  const r = [...ranges].sort((a, b) => a[0] - b[0])
  const out = []
  for (const x of r) {
    const last = out[out.length - 1]
    if (last && x[0] <= last[1]) last[1] = Math.max(last[1], x[1])
    else out.push([...x])
  }
  return out
}

export function segments(text, ranges) {
  const segs = []
  let cur = 0
  ranges.forEach(([a, b], k) => {
    if (a > cur) segs.push({ t: text.slice(cur, a), hl: false })
    segs.push({ t: text.slice(a, b), hl: true, k })
    cur = b
  })
  if (cur < text.length) segs.push({ t: text.slice(cur), hl: false })
  return segs
}
