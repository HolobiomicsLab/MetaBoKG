<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick, markRaw } from 'vue'
import { normMap, findEvidence, segments } from './highlight.js'

const VERDICTS = [
  { key: 'ok', label: 'Correct', hotkey: '1' },
  { key: 'wrong', label: 'Wrong', hotkey: '2' },
  { key: 'unsure', label: 'Unsure', hotkey: '3' },
]

// ---------- persistence of view state (per browser) ----------
function load(k, d) { try { const v = localStorage.getItem('me:' + k); return v ? JSON.parse(v) : d } catch { return d } }
function save(k, v) { try { localStorage.setItem('me:' + k, JSON.stringify(v)) } catch { /* ignore */ } }

// ---------- data ----------
const rows = ref([])
const verdicts = ref({})
const error = ref('')
const papers = ref({}) // path -> {text, nm} | {error} | {loading}
const activePath = ref(null)

const filters = ref(load('filters', { field: '', file: '', study: '', status: 'all', hideEmpty: false }))
const currentId = ref(load('currentId', null))
watch(filters, v => save('filters', v), { deep: true })
watch(currentId, v => save('currentId', v))

onMounted(async () => {
  try {
    const [r, v] = await Promise.all([fetch('/api/rows'), fetch('/api/verdicts')])
    if (!r.ok) throw new Error(await r.text())
    rows.value = await r.json()
    verdicts.value = await v.json()
  } catch (e) { error.value = String(e.message || e) }
})

const byId = computed(() => Object.fromEntries(rows.value.map(r => [r.id, r])))
const fields = computed(() => [...new Set(rows.value.map(r => r.field))].sort())
const files = computed(() => [...new Set(rows.value.map(r => r.file))])
const isEmpty = r => !r.evidence || /^not stated$/i.test(r.evidence) || /^not stated$/i.test(r.value)

// Membership is frozen while reviewing: setting a verdict under the
// "unreviewed" filter must not make the current row vanish.
const filteredIds = ref([])
function applyFilters() {
  const f = filters.value
  const q = f.study.trim().toLowerCase()
  filteredIds.value = rows.value.filter(r => {
    if (f.field && r.field !== f.field) return false
    if (f.file && r.file !== f.file) return false
    if (q && !r.study.toLowerCase().includes(q)) return false
    if (f.hideEmpty && isEmpty(r)) return false
    const v = verdicts.value[r.id]?.verdict
    if (f.status === 'unreviewed' && v) return false
    if (['ok', 'wrong', 'unsure'].includes(f.status) && v !== f.status) return false
    return true
  }).map(r => r.id)
  if (!filteredIds.value.includes(currentId.value)) currentId.value = filteredIds.value[0] ?? null
}
watch(filters, applyFilters, { deep: true })
watch(rows, applyFilters)

const idx = computed(() => filteredIds.value.indexOf(currentId.value))
const row = computed(() => byId.value[currentId.value] ?? null)
const verdict = computed(() => (row.value && verdicts.value[row.value.id]) || null)

const reviewed = computed(() => filteredIds.value.filter(id => verdicts.value[id]?.verdict).length)
const counts = computed(() => {
  const c = { ok: 0, wrong: 0, unsure: 0 }
  for (const v of Object.values(verdicts.value)) if (c[v.verdict] !== undefined) c[v.verdict]++
  return c
})

const sameStudy = computed(() => row.value ? rows.value.filter(r => r.study === row.value.study) : [])

// ---------- navigation ----------
function go(delta) {
  const n = filteredIds.value.length
  if (!n) return
  const i = Math.min(n - 1, Math.max(0, idx.value + delta))
  currentId.value = filteredIds.value[i]
}
function nextUnreviewed() {
  const ids = filteredIds.value
  for (let k = 1; k <= ids.length; k++) {
    const id = ids[(idx.value + k) % ids.length]
    if (!verdicts.value[id]?.verdict) { currentId.value = id; return }
  }
}
function jump(id) {
  if (!filteredIds.value.includes(id)) { filters.value = { ...filters.value, field: '', file: '', status: 'all', hideEmpty: false, study: '' } }
  nextTick(() => { currentId.value = id })
}

// ---------- verdicts ----------
const comment = ref('')
watch(row, r => { comment.value = (r && verdicts.value[r.id]?.comment) || '' }, { immediate: true })

async function persist(id, entry) {
  if (entry) verdicts.value = { ...verdicts.value, [id]: entry }
  else { const { [id]: _, ...rest } = verdicts.value; verdicts.value = rest }
  await fetch('/api/verdicts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, entry }) })
}
function entryFor(r, patch) {
  const prev = verdicts.value[r.id] || {}
  const e = { study: r.study, field: r.field, value: r.value, verdict: prev.verdict || null, comment: prev.comment || '', ...patch }
  return e.verdict || e.comment ? e : null
}
function setVerdict(k) {
  const r = row.value
  if (!r) return
  const same = verdicts.value[r.id]?.verdict === k
  persist(r.id, entryFor(r, { verdict: same ? null : k }))
}
function saveComment() {
  const r = row.value
  if (!r || (verdicts.value[r.id]?.comment || '') === comment.value) return
  persist(r.id, entryFor(r, { comment: comment.value }))
}

// ---------- papers + highlight ----------
async function ensurePaper(p) {
  if (papers.value[p]) return
  papers.value = { ...papers.value, [p]: { loading: true } }
  let entry
  try {
    const res = await fetch('/api/paper?path=' + encodeURIComponent(p))
    if (!res.ok) throw new Error(await res.text())
    const text = await res.text()
    entry = markRaw({ text, nm: markRaw(normMap(text)) })
  } catch (e) { entry = { error: String(e.message || e) } }
  papers.value = { ...papers.value, [p]: entry }
}

const matches = computed(() => {
  const out = {}
  const r = row.value
  if (!r) return out
  for (const p of r.papers) {
    const doc = papers.value[p.path]
    out[p.path] = doc?.nm ? findEvidence(doc.nm, r.evidence) : null
  }
  return out
})

function pickPaper(r) {
  const order = { exact: 0, partial: 1, missing: 2, none: 3 }
  const ranked = [...r.papers].sort((a, b) => {
    const sa = r.source && a.label === r.source ? -1 : 0
    const sb = r.source && b.label === r.source ? -1 : 0
    if (sa !== sb) return sa - sb
    return (order[matches.value[a.path]?.status] ?? 4) - (order[matches.value[b.path]?.status] ?? 4)
  })
  return ranked[0]?.path ?? null
}

watch(row, async r => {
  activePath.value = null
  if (!r) return
  await Promise.all(r.papers.map(p => ensurePaper(p.path)))
  if (row.value !== r) return
  activePath.value = pickPaper(r)
  await nextTick()
  scrollToMark()
}, { immediate: true })

const activeDoc = computed(() => activePath.value ? papers.value[activePath.value] : null)
const activeMatch = computed(() => activePath.value ? matches.value[activePath.value] : null)
const segs = computed(() => activeDoc.value?.text ? segments(activeDoc.value.text, activeMatch.value?.ranges || []) : [])

const bestStatus = computed(() => {
  const ss = Object.values(matches.value).map(m => m?.status)
  for (const s of ['exact', 'partial', 'missing', 'none']) if (ss.includes(s)) return s
  return row.value?.papers.length ? 'loading' : 'no paper'
})

const paperEl = ref(null)
function scrollToMark() {
  const m = paperEl.value?.querySelector('mark')
  if (m) m.scrollIntoView({ block: 'center' })
  else if (paperEl.value) paperEl.value.scrollTop = 0
}
function cyclePaper() {
  const ps = row.value?.papers || []
  if (ps.length < 2) return
  const i = ps.findIndex(p => p.path === activePath.value)
  activePath.value = ps[(i + 1) % ps.length].path
  nextTick(scrollToMark)
}
function selectPaper(p) { activePath.value = p; nextTick(scrollToMark) }

// ---------- keyboard ----------
const commentEl = ref(null)
function onKey(e) {
  const tag = e.target.tagName
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) {
    if (e.key === 'Escape') e.target.blur()
    return
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return
  const k = e.key
  if (k === 'ArrowRight') go(1)
  else if (k === 'ArrowLeft') go(-1)
  else if (k === 'n') nextUnreviewed()
  else if (k === 'p') cyclePaper()
  else if (k === 'h') scrollToMark()
  else if (k === 'c') commentEl.value?.focus()
  else if (k === '0') { const r = row.value; if (r) persist(r.id, entryFor(r, { verdict: null })) }
  else {
    const v = VERDICTS.find(v => v.hotkey === k)
    if (!v) return
    setVerdict(v.key)
  }
  e.preventDefault()
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))

const fmtCurrent = c => c ? `${c.existing_values?.length ? c.existing_values.join(' | ') : '(none)'} — ${Math.round((c.fraction_missing ?? 0) * 100)}% missing` : ''
</script>

<template>
  <div v-if="error" class="error">Could not load data: {{ error }}</div>
  <div v-else class="layout">
    <header class="bar">
      <strong class="brand">Evidence review</strong>
      <select v-model="filters.field" title="Field">
        <option value="">All fields</option>
        <option v-for="f in fields" :key="f" :value="f">{{ f }}</option>
      </select>
      <select v-model="filters.file" title="Output file">
        <option value="">All files</option>
        <option v-for="f in files" :key="f" :value="f">{{ f }}</option>
      </select>
      <input v-model="filters.study" placeholder="Study…" size="12" />
      <select v-model="filters.status" title="Review status">
        <option value="all">All rows</option>
        <option value="unreviewed">Unreviewed</option>
        <option value="ok">Correct</option>
        <option value="wrong">Wrong</option>
        <option value="unsure">Unsure</option>
      </select>
      <label class="chk"><input type="checkbox" v-model="filters.hideEmpty" /> hide "not stated"</label>
      <span class="spacer" />
      <span class="progress">
        <b>{{ idx + 1 }}</b> / {{ filteredIds.length }} · reviewed {{ reviewed }}
        · <span class="c-ok">✓{{ counts.ok }}</span> <span class="c-wrong">✗{{ counts.wrong }}</span> <span class="c-unsure">?{{ counts.unsure }}</span>
      </span>
      <button @click="go(-1)" title="Previous (←)">←</button>
      <button @click="go(1)" title="Next (→)">→</button>
    </header>

    <aside class="side" v-if="row">
      <div class="meta">
        <span class="study">{{ row.study }}</span>
        <span class="tag">{{ row.file }}:{{ row.line }}</span>
        <span v-if="row.source" class="tag proto">source: {{ row.source }}</span>
      </div>
      <div class="field">{{ row.field }}</div>
      <div class="value">{{ row.value }}</div>
      <div class="scope">scope: <b>{{ row.scope_body_part }}</b>
        <template v-if="row.body_parts"> · samples: {{ Object.entries(row.body_parts).map(([k, n]) => `${k} (${n})`).join(', ') }}</template>
      </div>
      <div v-if="row.current" class="current">current metadata: {{ fmtCurrent(row.current) }}</div>

      <div class="evlabel">Evidence <span class="badge" :class="bestStatus">{{ bestStatus }}<template v-if="activeMatch && activeMatch.status === 'partial'"> {{ Math.round(activeMatch.coverage * 100) }}%</template></span></div>
      <blockquote class="evidence">{{ row.evidence || '(empty)' }}</blockquote>

      <div class="verdicts">
        <button v-for="v in VERDICTS" :key="v.key" :class="['vbtn', v.key, { on: verdict?.verdict === v.key }]" @click="setVerdict(v.key)">
          <kbd>{{ v.hotkey }}</kbd> {{ v.label }}
        </button>
      </div>
      <textarea ref="commentEl" v-model="comment" @blur="saveComment" rows="3" placeholder="Comment / correct value (c to focus, Esc to leave)" />

      <div class="keys">← → navigate · <kbd>n</kbd> next unreviewed · <kbd>1</kbd><kbd>2</kbd><kbd>3</kbd> verdict · <kbd>0</kbd> clear · <kbd>p</kbd> next paper · <kbd>h</kbd> back to highlight</div>

      <div class="others">
        <div class="otitle">Same study ({{ sameStudy.length }})</div>
        <div v-for="r in sameStudy" :key="r.id" :class="['orow', { cur: r.id === row.id }]" @click="jump(r.id)">
          <span :class="['dot', verdicts[r.id]?.verdict]" />
          <span class="of">{{ r.field }}</span>
          <span class="ov">{{ r.value }}</span>
        </div>
      </div>
    </aside>
    <aside class="side empty" v-else>No rows match the filters.</aside>

    <main class="main" v-if="row">
      <nav class="tabs">
        <button v-for="p in row.papers" :key="p.path" :class="['tab', { on: p.path === activePath }]" @click="selectPaper(p.path)" :title="p.path">
          <span :class="['dot', matches[p.path]?.status]" />
          <span v-if="p.kind === 'protocol'" class="ptag">protocol</span>
          {{ p.label }}
        </button>
        <span v-if="!row.papers.length" class="muted">No paper linked to this study in its batch file.</span>
      </nav>
      <div class="paper" ref="paperEl">
        <div v-if="activeDoc?.loading" class="muted">Loading…</div>
        <div v-else-if="activeDoc?.error" class="error">{{ activeDoc.error }}</div>
        <template v-else v-for="(s, i) in segs" :key="i"><mark v-if="s.hl" :class="activeMatch?.status">{{ s.t }}</mark><template v-else>{{ s.t }}</template></template>
      </div>
    </main>
  </div>
</template>
