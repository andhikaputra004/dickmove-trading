import { useCallback, useEffect, useState } from 'react'
import {
  api,
  type HypothesisNote,
  type HypothesisRevision,
  type Project,
  type ProjectDetail,
  type ProjectStatus,
  type ProjectSummary,
  type RevisionDiff,
  type RunSummary,
} from './api'
import { describeChange, STATUS as EXP_STATUS, VERDICT } from './FindingsPanel'
import { formatNumber, formatTime } from './format'
import { STATUS as STUDY_STATUS } from './SelectionPanel'
import { Button, Callout, Dropdown, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

export const PROJECT_STATUS_LABEL: Record<ProjectStatus, string> = {
  active: 'Aktif',
  paused: 'Dijeda',
  completed: 'Selesai',
  archived: 'Diarsipkan',
}

export const STATUS_OPTIONS: { value: ProjectStatus; label: string }[] = [
  { value: 'active', label: 'Aktif' },
  { value: 'paused', label: 'Dijeda' },
  { value: 'completed', label: 'Selesai' },
  { value: 'archived', label: 'Diarsipkan' },
]

export const STATUS_FILTER_OPTIONS = [
  { value: 'active', label: 'Aktif saja' },
  { value: 'all', label: 'Semua status' },
  { value: 'paused', label: 'Dijeda' },
  { value: 'completed', label: 'Selesai' },
  { value: 'archived', label: 'Diarsipkan' },
]

/** Safe localStorage fallback: if the stored project was deleted, clear the selection instead of breaking UI. */
export function sanitizeActiveProjectId(storedId: string, projects: Pick<Project, 'id'>[]): string {
  return storedId && projects.some((p) => p.id === storedId) ? storedId : ''
}

export function filterProjects(projects: Project[], status: string, query: string): Project[] {
  const needle = query.trim().toLowerCase()
  return projects.filter((p) => {
    if (status !== 'all' && p.status !== status) return false
    if (!needle) return true
    return p.name.toLowerCase().includes(needle)
      || p.thesis.toLowerCase().includes(needle)
      || p.goal.toLowerCase().includes(needle)
  })
}

/** ADHD-friendly 1-line focus context strip: always shows what thesis/hypothesis is currently in focus. */
export function ActiveProjectStrip({
  project,
  detail,
  onOpen,
  onClear,
}: {
  project: Project | null
  detail?: ProjectDetail | null
  onOpen: () => void
  onClear: () => void
}) {
  if (!project) return null
  const counts = detail?.counts ?? project.counts
  const latestHyp = detail?.summary.latest_hypothesis ?? null
  return (
    <div className="project-strip" role="region" aria-label="Proyek aktif" data-testid="active-project-strip">
      <div className="project-strip-main">
        <b>Fokus proyek: {project.name}</b>
        <span className="badge" data-testid="strip-status">{PROJECT_STATUS_LABEL[project.status]}</span>
        {project.thesis && <span className="project-strip-thesis" title={project.thesis}>Tesis: {project.thesis}</span>}
        {latestHyp && <span className="note" data-testid="strip-hypothesis">Hipotesis: {latestHyp.title} (rev {latestHyp.latest_rev})</span>}
        <span className="note" data-testid="strip-counts">
          {counts.runs} run · {counts.experiments} eksp · {counts.selection_studies} seleksi · {counts.locks} lock · {counts.hypotheses} hipotesis
        </span>
      </div>
      <div className="project-strip-actions">
        <Button size="extra-small" variant="secondary" onClick={onOpen}>Buka proyek</Button>
        <Button size="extra-small" variant="tertiary" onClick={onClear}>Lepas fokus</Button>
      </div>
    </div>
  )
}

export function ProjectExportLinks({ projectId }: { projectId: string }) {
  return (
    <p className="exports" aria-label="Ekspor proyek" data-testid="project-exports">
      <a className="download" href={api.projectExportUrl(projectId, 'md')} download>Unduh Markdown (.md)</a>
      <a className="download" href={api.projectExportUrl(projectId, 'md-diff')} download>Unduh Markdown + Diff</a>
      <a className="download" href={api.projectExportUrl(projectId, 'json')} download>Unduh JSON (.json)</a>
    </p>
  )
}

/** One-glance progress & lock summary card: runs, experiments, selection studies and locked records. */
export function ProjectProgressView({
  summary,
  onOpenRun,
  onDetachRun,
}: {
  summary: ProjectSummary
  onOpenRun?: (runId: string) => void
  onDetachRun?: (runId: string) => void
}) {
  const c = summary.counts
  return (
    <div data-testid="project-progress">
      <div className="stats">
        <div><small>Run</small><b data-testid="count-runs">{c.runs}</b></div>
        <div><small>Walk-forward</small><b>{c.runs_walk_forward}</b></div>
        <div><small>Eksperimen</small><b data-testid="count-experiments">{c.experiments}</b></div>
        <div><small>Selection</small><b data-testid="count-studies">{c.selection_studies}</b></div>
        <div><small>Locks</small><b data-testid="count-locks">{c.locks}</b></div>
        <div><small>Hipotesis</small><b data-testid="count-hypotheses">{c.hypotheses}</b></div>
      </div>
      {(summary.symbols.length > 0 || summary.strategies.length > 0) && (
        <p className="note">
          {summary.symbols.length > 0 && <>Simbol: {summary.symbols.join(', ')} · </>}
          {summary.strategies.length > 0 && <>Strategi: {summary.strategies.join(', ')}</>}
          {c.active_seals > 0 && <> · <b className="badge loss">{c.active_seals} segel aktif</b></>}
        </p>
      )}

      <h4>Run terlampir ({summary.items.runs.length})</h4>
      {summary.items.runs.length === 0 ? (
        <p className="note">Belum ada run terlampir di proyek ini.</p>
      ) : (
        <Table aria-label="Run proyek">
          <TableHeader>
            <TableRow>
              <TableHead>Run</TableHead><TableHead>Net</TableHead><TableHead>PF</TableHead><TableHead>Trade</TableHead><TableHead>Status</TableHead><TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {summary.items.runs.map((r) => (
              <TableRow key={r.id} data-testid="project-run-row">
                <TableCell>
                  {!r.deleted && !r.sealed && onOpenRun ? (
                    <Button size="extra-small" variant="tertiary" onClick={() => onOpenRun(r.id)}>
                      {r.kind === 'walk-forward' ? 'WF · ' : ''}{r.strategy} {r.symbol} {r.timeframe}
                    </Button>
                  ) : (
                    <span>{r.deleted ? `Run ${r.id}` : `${r.strategy} ${r.symbol} ${r.timeframe}`}</span>
                  )}
                </TableCell>
                <TableCell>{r.sealed ? 'disembunyikan' : r.metrics ? formatNumber(r.metrics.net_profit) : '–'}</TableCell>
                <TableCell>{r.sealed ? '–' : r.metrics ? formatNumber(r.metrics.profit_factor) : '–'}</TableCell>
                <TableCell>{r.sealed ? '–' : r.metrics ? r.metrics.trades : '–'}</TableCell>
                <TableCell>
                  {r.deleted && <b className="badge loss">terhapus</b>}
                  {r.sealed && <b className="badge loss">tersegel</b>}
                  {r.locked && <b className="badge">locked</b>}
                  {r.legacy && <b className="badge">legacy</b>}
                  {!r.deleted && !r.sealed && !r.locked && !r.legacy && <span className="note">ok</span>}
                </TableCell>
                <TableCell>
                  {onDetachRun && (
                    <Button size="extra-small" variant="tertiary" onClick={() => onDetachRun(r.id)}>Lepas</Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {summary.items.experiments.length > 0 && (
        <details open>
          <summary>Eksperimen ({summary.items.experiments.length})</summary>
          <Table aria-label="Eksperimen proyek">
            <TableHeader><TableRow><TableHead>Perubahan</TableHead><TableHead>Status</TableHead><TableHead>Verdict</TableHead><TableHead>Δ exp</TableHead></TableRow></TableHeader>
            <TableBody>
              {summary.items.experiments.map((e) => (
                <TableRow key={e.id} data-testid="project-exp-row">
                  <TableCell>{e.deleted ? e.id : describeChange(e.change)}</TableCell>
                  <TableCell>{e.deleted ? 'terhapus' : (EXP_STATUS[e.status ?? ''] ?? e.status ?? '–')}</TableCell>
                  <TableCell>{e.sealed ? 'tersegel' : e.comparison ? (VERDICT[e.comparison.verdict] ?? e.comparison.verdict) : '–'}</TableCell>
                  <TableCell>{e.sealed ? 'disembunyikan' : e.comparison ? formatNumber(e.comparison.delta.expectancy) : '–'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </details>
      )}

      {summary.items.selection_studies.length > 0 && (
        <details open>
          <summary>Selection Studies ({summary.items.selection_studies.length})</summary>
          <Table aria-label="Selection studies proyek">
            <TableHeader><TableRow><TableHead>Study</TableHead><TableHead>Status</TableHead><TableHead>Segel</TableHead><TableHead>Kandidat</TableHead></TableRow></TableHeader>
            <TableBody>
              {summary.items.selection_studies.map((s) => (
                <TableRow key={s.id} data-testid="project-study-row">
                  <TableCell>{s.deleted ? s.id : `${s.name || s.id} · ${s.symbol} ${s.strategy}`}</TableCell>
                  <TableCell>{s.deleted ? 'terhapus' : (STUDY_STATUS[s.status ?? ''] ?? s.status ?? '–')}</TableCell>
                  <TableCell>{s.seal_active ? <b className="badge loss">segel aktif</b> : <span className="note">lepas</span>}</TableCell>
                  <TableCell>{s.locked ? `#${s.locked.candidate}` : '–'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </details>
      )}

      {summary.items.locks.length > 0 && (
        <details open>
          <summary>Locks mode locked ({summary.items.locks.length})</summary>
          <Table aria-label="Locks proyek">
            <TableHeader><TableRow><TableHead>Run ID</TableHead><TableHead>Strategi</TableHead><TableHead>Status</TableHead><TableHead>SHA strategi</TableHead></TableRow></TableHeader>
            <TableBody>
              {summary.items.locks.map((lk) => (
                <TableRow key={`${lk.run_id}-${lk.strategy_sha256}`} data-testid="project-lock-row">
                  <TableCell>{lk.run_id}</TableCell>
                  <TableCell>{lk.strategy ? `${lk.strategy} ${lk.symbol ?? ''}` : '–'}</TableCell>
                  <TableCell>{lk.run_deleted ? <b className="badge loss">run terhapus</b> : lk.sealed ? <b className="badge loss">tersegel</b> : <b className="badge">locked</b>}</TableCell>
                  <TableCell><code>{lk.strategy_sha256.slice(0, 10)}</code></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </details>
      )}
    </div>
  )
}

/** Deterministic line-by-line revision diff view. */
export function RevisionDiffView({ diff }: { diff: RevisionDiff }) {
  return (
    <div data-testid="revision-diff">
      <p className="note">
        Banding rev {diff.from_rev} → rev {diff.to_rev}:{' '}
        <b className="win">+{diff.summary.added_lines}</b> / <b className="loss">-{diff.summary.removed_lines}</b> baris
        {!diff.changed && ' (tidak ada perubahan teks)'}
      </p>
      {diff.changed ? (
        <div className="diff-view" role="region" aria-label="Diff revisi hipotesis">
          {diff.lines.map((line, i) => (
            <div key={i} className={`diff-line diff-${line.kind}`} data-testid={`diff-line-${line.kind}`}>
              <span className="ln">{line.old_line ?? ''}</span>
              <span className="ln">{line.new_line ?? ''}</span>
              <span>{line.kind === 'added' ? '+' : line.kind === 'removed' ? '-' : ' '}</span>
              <span>{line.text}</span>
            </div>
          ))}
        </div>
      ) : (
        <Callout variant="info" description="Tidak ada perubahan antara kedua revisi yang dipilih." />
      )}
    </div>
  )
}

/** Pure reader & diff comparator for dated hypothesis revisions. */
export function HypothesisRevisionView({
  note,
  revisions,
  selectedRev,
  onSelectRev,
  diff,
  fromRev,
  toRev,
  onFromRev,
  onToRev,
}: {
  note: HypothesisNote
  revisions: HypothesisRevision[]
  selectedRev: number
  onSelectRev: (rev: number) => void
  diff: RevisionDiff | null
  fromRev: number
  toRev: number
  onFromRev: (rev: number) => void
  onToRev: (rev: number) => void
}) {
  const current = revisions.find((r) => r.rev === selectedRev) ?? revisions[revisions.length - 1] ?? null
  const revOptions = revisions.map((r) => ({ value: String(r.rev), label: `rev ${r.rev} · ${formatTime(r.created_at).slice(0, 16)}` }))
  return (
    <section aria-label="Histori revisi hipotesis" data-testid="hypothesis-revisions">
      <h4>{note.title} (rev {note.latest_rev})</h4>
      <div className="row">
        {revisions.map((r) => (
          <Button key={r.rev} size="extra-small" variant={r.rev === current?.rev ? 'primary' : 'secondary'} onClick={() => onSelectRev(r.rev)}>
            rev {r.rev}
          </Button>
        ))}
      </div>
      {current && (
        <div data-testid="revision-read">
          <p className="note">
            rev {current.rev} · {formatTime(current.created_at)} UTC
            {current.change_note ? ` · ${current.change_note}` : ''}
            {current.linked_run_id ? ` · run:${current.linked_run_id}` : ''}
          </p>
          <pre className="revision-body">{current.body}</pre>
        </div>
      )}
      {revisions.length >= 2 && (
        <details open>
          <summary>Bandingkan revisi (diff)</summary>
          <div className="row">
            <Dropdown label="Dari revisi" value={String(fromRev)} options={revOptions} onChange={(v) => onFromRev(Number(v))} />
            <span>→</span>
            <Dropdown label="Ke revisi" value={String(toRev)} options={revOptions} onChange={(v) => onToRev(Number(v))} />
          </div>
          {diff && <RevisionDiffView diff={diff} />}
        </details>
      )}
    </section>
  )
}

interface PanelProps {
  projects: Project[]
  activeProjectId: string
  onSelectActive: (id: string) => void
  onChanged: () => void
  onOpenRun: (runId: string) => void
  onClose: () => void
}

/** Main Research Projects panel: list & quick-create, progress/lock overview & export, dated hypothesis notes with read/diff. */
export function ProjectsPanel({ projects, activeProjectId, onSelectActive, onChanged, onOpenRun, onClose }: PanelProps) {
  const [statusFilter, setStatusFilter] = useState('active')
  const [search, setSearch] = useState('')
  const [selectedId, setSelectedId] = useState(() => activeProjectId || projects[0]?.id || '')
  const [detail, setDetail] = useState<ProjectDetail | null>(null)
  const [allRuns, setAllRuns] = useState<RunSummary[]>([])
  const [attachRunId, setAttachRunId] = useState('')

  // Quick-create state (name only required)
  const [newName, setNewName] = useState('')
  const [newThesis, setNewThesis] = useState('')
  const [newGoal, setNewGoal] = useState('')

  // Edit project state
  const [editThesis, setEditThesis] = useState('')
  const [editGoal, setEditGoal] = useState('')
  const [editStatus, setEditStatus] = useState<ProjectStatus>('active')

  // Hypotheses state
  const [notes, setNotes] = useState<HypothesisNote[]>([])
  const [selectedNoteId, setSelectedNoteId] = useState('')
  const [revisions, setRevisions] = useState<HypothesisRevision[]>([])
  const [readRev, setReadRev] = useState(1)
  const [fromRev, setFromRev] = useState(1)
  const [toRev, setToRev] = useState(1)
  const [diff, setDiff] = useState<RevisionDiff | null>(null)
  const [noteTitle, setNoteTitle] = useState('')
  const [noteBody, setNoteBody] = useState('')
  const [revBody, setRevBody] = useState('')
  const [revChangeNote, setRevChangeNote] = useState('')

  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const visible = filterProjects(projects, statusFilter, search)

  useEffect(() => {
    if (activeProjectId && projects.some((p) => p.id === activeProjectId)) {
      setSelectedId((prev) => prev || activeProjectId)
    } else if (selectedId && !projects.some((p) => p.id === selectedId)) {
      setSelectedId(projects[0]?.id ?? '')
    } else if (!selectedId && projects[0]) {
      setSelectedId(projects[0].id)
    }
  }, [projects, activeProjectId])

  const loadDetail = useCallback(async (id: string) => {
    if (!id) { setDetail(null); setNotes([]); return }
    try {
      const [d, h, runsList] = await Promise.all([api.project(id), api.hypotheses(id), api.runs()])
      setDetail(d)
      setEditThesis(d.thesis)
      setEditGoal(d.goal)
      setEditStatus(d.status)
      setNotes(h)
      setAllRuns(runsList)
      setSelectedNoteId((prev) => (h.some((n) => n.id === prev) ? prev : h[0]?.id ?? ''))
    } catch (e) { setError((e as Error).message) }
  }, [])

  useEffect(() => { void loadDetail(selectedId) }, [selectedId, loadDetail])

  useEffect(() => {
    if (!selectedId || !selectedNoteId) { setRevisions([]); setDiff(null); return }
    let live = true
    api.hypothesisRevisions(selectedId, selectedNoteId).then(({ revisions: revs }) => {
      if (!live) return
      setRevisions(revs)
      const latest = revs[revs.length - 1]
      if (latest) {
        setReadRev(latest.rev)
        setRevBody(latest.body)
        setFromRev(revs.length >= 2 ? revs[revs.length - 2].rev : latest.rev)
        setToRev(latest.rev)
      }
    }).catch((e) => live && setError((e as Error).message))
    return () => { live = false }
  }, [selectedId, selectedNoteId])

  useEffect(() => {
    if (!selectedId || !selectedNoteId || revisions.length < 2) { setDiff(null); return }
    let live = true
    api.diffHypothesis(selectedId, selectedNoteId, fromRev, toRev)
      .then((d) => live && setDiff(d))
      .catch((e) => live && setError((e as Error).message))
    return () => { live = false }
  }, [selectedId, selectedNoteId, fromRev, toRev, revisions.length])

  async function runAction(fn: () => Promise<void>) {
    setBusy(true); setError('')
    try { await fn() } catch (e) { setError((e as Error).message) }
    setBusy(false)
  }

  const createProject = () => runAction(async () => {
    const created = await api.createProject({ name: newName, thesis: newThesis, goal: newGoal })
    setNewName(''); setNewThesis(''); setNewGoal('')
    setSelectedId(created.id)
    onSelectActive(created.id)
    onChanged()
  })

  const saveProject = () => runAction(async () => {
    if (!detail) return
    await api.updateProject(detail.id, { thesis: editThesis, goal: editGoal, status: editStatus })
    onChanged()
    await loadDetail(detail.id)
  })

  const removeProject = () => runAction(async () => {
    if (!detail) return
    const doomed = detail.id
    await api.deleteProject(doomed)
    if (activeProjectId === doomed) onSelectActive('')
    setSelectedId('')
    setDetail(null)
    onChanged()
  })

  const attachRun = () => runAction(async () => {
    if (!detail || !attachRunId) return
    await api.attachProjectItem(detail.id, 'run', attachRunId)
    setAttachRunId('')
    onChanged()
    await loadDetail(detail.id)
  })

  const detachRun = (runId: string) => runAction(async () => {
    if (!detail) return
    await api.detachProjectItem(detail.id, 'run', runId)
    onChanged()
    await loadDetail(detail.id)
  })

  const addNote = () => runAction(async () => {
    if (!detail) return
    const created = await api.createHypothesis(detail.id, { title: noteTitle, body: noteBody, change_note: 'Versi awal' })
    setNoteTitle(''); setNoteBody('')
    setSelectedNoteId(created.id)
    onChanged()
    await loadDetail(detail.id)
  })

  const addRevision = () => runAction(async () => {
    if (!detail || !selectedNoteId) return
    const updated = await api.createHypothesisRevision(detail.id, selectedNoteId, { body: revBody, change_note: revChangeNote })
    setRevChangeNote('')
    onChanged()
    await loadDetail(detail.id)
    const { revisions: revs } = await api.hypothesisRevisions(detail.id, selectedNoteId)
    setRevisions(revs)
    setReadRev(updated.latest_rev)
    setFromRev(Math.max(1, updated.latest_rev - 1))
    setToRev(updated.latest_rev)
  })

  const attachedIds = new Set((detail?.summary.items.runs ?? []).map((r) => r.id))
  const unattachedRuns = allRuns.filter((r) => !attachedIds.has(r.id))
  const selectedNote = notes.find((n) => n.id === selectedNoteId) ?? null

  return (
    <section className="panel projects-panel" aria-label="Proyek Riset" data-testid="projects-panel">
      <div className="column">
        <div className="row">
          <h3>Proyek Riset</h3>
          <Button size="extra-small" variant="secondary" onClick={onClose}>Tutup</Button>
        </div>
        <Dropdown label="Filter status proyek" value={statusFilter} options={STATUS_FILTER_OPTIONS} onChange={setStatusFilter} />
        <Input size="small" aria-label="Cari proyek" placeholder="Cari nama / tesis…" value={search} onChange={(e) => setSearch(e.target.value)} />
        <details open={projects.length === 0}>
          <summary>+ Proyek baru</summary>
          <label>Nama<Input size="small" aria-label="Nama proyek baru" placeholder="mis. Breakout London XAU" value={newName} onChange={(e) => setNewName(e.target.value)} /></label>
          <label>Tesis<Input size="small" aria-label="Tesis proyek baru" placeholder="opsional" value={newThesis} onChange={(e) => setNewThesis(e.target.value)} /></label>
          <label>Tujuan<Input size="small" aria-label="Tujuan proyek baru" placeholder="opsional" value={newGoal} onChange={(e) => setNewGoal(e.target.value)} /></label>
          <Button size="small" variant="primary" disabled={busy || !newName.trim()} onClick={createProject}>Buat proyek</Button>
        </details>
        {visible.length === 0 ? (
          <p className="note">Tidak ada proyek untuk filter ini.</p>
        ) : (
          visible.map((p) => (
            <button key={p.id} type="button" className={`project-card ${selectedId === p.id ? 'active' : ''}`}
              onClick={() => setSelectedId(p.id)}>
              <span><b>{p.name}</b> <span className="badge">{PROJECT_STATUS_LABEL[p.status]}</span>{activeProjectId === p.id && <span className="badge">Fokus</span>}</span>
              {p.thesis && <small className="note">{p.thesis.slice(0, 80)}</small>}
              <small className="note">{p.counts.runs} run · {p.counts.experiments} eksp · {p.counts.locks} lock · {p.counts.hypotheses} hip</small>
            </button>
          ))
        )}
      </div>

      <div className="column grow">
        {error && <Callout variant="danger" description={error} />}
        {!detail ? (
          <p className="note">Pilih atau buat proyek riset di sebelah kiri.</p>
        ) : (
          <>
            <div className="row">
              <h3>{detail.name}</h3>
              <span className="badge">{PROJECT_STATUS_LABEL[detail.status]}</span>
              {activeProjectId === detail.id ? (
                <Button size="extra-small" variant="secondary" onClick={() => onSelectActive('')}>Lepas fokus</Button>
              ) : (
                <Button size="extra-small" variant="primary" onClick={() => onSelectActive(detail.id)}>Jadikan proyek aktif</Button>
              )}
              <Button size="extra-small" variant="secondary" buttonType="destructive" disabled={busy} onClick={removeProject}
                title="Hanya menghapus proyek dan catatan hipotesisnya; run/eksperimen/lock tetap aman">Hapus proyek</Button>
            </div>
            <p className="note">Dibuat {formatTime(detail.created_at)} UTC · Diperbarui {formatTime(detail.updated_at)} UTC</p>
            <ProjectExportLinks projectId={detail.id} />
            <details>
              <summary>Tesis, tujuan &amp; status</summary>
              <label>Status<Dropdown label="Status proyek" value={editStatus} options={STATUS_OPTIONS} onChange={(v) => setEditStatus(v as ProjectStatus)} /></label>
              <label>Tesis<textarea className="textarea-plain" aria-label="Tesis proyek" value={editThesis} onChange={(e) => setEditThesis(e.target.value)} /></label>
              <label>Tujuan<textarea className="textarea-plain" aria-label="Tujuan proyek" value={editGoal} onChange={(e) => setEditGoal(e.target.value)} /></label>
              <Button size="small" variant="secondary" disabled={busy} onClick={saveProject}>Simpan perubahan</Button>
            </details>
            {unattachedRuns.length > 0 && (
              <div className="row">
                <Dropdown label="Pasang run ke proyek" placeholder="Pilih run untuk dipasang…" value={attachRunId}
                  options={unattachedRuns.map((r) => ({ value: r.id, label: `${r.strategy} ${r.symbol} ${r.timeframe} (${r.id.slice(0, 6)})` }))}
                  onChange={setAttachRunId} />
                <Button size="small" variant="secondary" disabled={busy || !attachRunId} onClick={attachRun}>Pasang run</Button>
              </div>
            )}
            <ProjectProgressView summary={detail.summary} onOpenRun={onOpenRun} onDetachRun={detachRun} />
          </>
        )}
      </div>

      <div className="column">
        <h3>Catatan Hipotesis</h3>
        {!detail ? (
          <p className="note">Pilih proyek untuk melihat catatan hipotesis bertanggal.</p>
        ) : (
          <>
            <details open={notes.length === 0}>
              <summary>+ Catatan hipotesis baru</summary>
              <label>Judul<Input size="small" aria-label="Judul hipotesis" placeholder="mis. Filter sesi London" value={noteTitle} onChange={(e) => setNoteTitle(e.target.value)} /></label>
              <textarea className="textarea-plain" aria-label="Isi hipotesis baru" placeholder="Tulis hipotesis bertanggal…" value={noteBody} onChange={(e) => setNoteBody(e.target.value)} />
              <Button size="small" variant="primary" disabled={busy || !noteTitle.trim() || !noteBody.trim()} onClick={addNote}>Simpan rev 1</Button>
            </details>
            {notes.length > 0 && (
              <div className="row">
                {notes.map((n) => (
                  <Button key={n.id} size="extra-small" variant={n.id === selectedNoteId ? 'primary' : 'secondary'} onClick={() => setSelectedNoteId(n.id)}>
                    {n.title} (r{n.latest_rev})
                  </Button>
                ))}
              </div>
            )}
            {selectedNote && revisions.length > 0 && (
              <>
                <HypothesisRevisionView
                  note={selectedNote}
                  revisions={revisions}
                  selectedRev={readRev}
                  onSelectRev={setReadRev}
                  diff={diff}
                  fromRev={fromRev}
                  toRev={toRev}
                  onFromRev={setFromRev}
                  onToRev={setToRev}
                />
                <details>
                  <summary>+ Simpan revisi baru (rev {selectedNote.latest_rev + 1})</summary>
                  <textarea className="textarea-plain" aria-label="Isi revisi baru" value={revBody} onChange={(e) => setRevBody(e.target.value)} />
                  <label>Catatan perubahan<Input size="small" aria-label="Catatan perubahan revisi" placeholder="opsional, mis. perketat SL" value={revChangeNote} onChange={(e) => setRevChangeNote(e.target.value)} /></label>
                  <Button size="small" variant="secondary" disabled={busy || !revBody.trim()} onClick={addRevision}>Simpan rev {selectedNote.latest_rev + 1}</Button>
                </details>
              </>
            )}
          </>
        )}
      </div>
    </section>
  )
}
