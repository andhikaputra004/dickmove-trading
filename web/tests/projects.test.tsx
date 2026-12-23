import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import {
  api,
  HttpError,
  type HypothesisNote,
  type HypothesisRevision,
  type Project,
  type ProjectDetail,
  type ProjectSummary,
  type RevisionDiff,
} from '../src/api'
import {
  ActiveProjectStrip,
  filterProjects,
  HypothesisRevisionView,
  ProjectExportLinks,
  ProjectProgressView,
  RevisionDiffView,
  sanitizeActiveProjectId,
} from '../src/ProjectsPanel'

const sampleProject = (extra: Partial<Project> = {}): Project => ({
  id: 'proj001',
  name: 'Breakout London XAU',
  thesis: 'Volatilitas open London memberi rasio R lebih sehat',
  goal: 'Stabil lintas 3 fold OOS',
  status: 'active',
  created_at: 1_700_000_000_000,
  updated_at: 1_700_050_000_000,
  archived_at: null,
  counts: { runs: 3, experiments: 1, selection_studies: 1, locks: 2, hypotheses: 1 },
  ...extra,
})

const sampleSummary: ProjectSummary = {
  project_id: 'proj001',
  version: 1,
  counts: {
    runs: 3, runs_backtest: 2, runs_walk_forward: 0, runs_deleted: 1, runs_sealed: 1,
    experiments: 1, experiments_by_status: { succeeded: 1 }, experiments_by_verdict: { better: 1 },
    selection_studies: 1, selection_studies_by_status: { locked: 1 }, active_seals: 1,
    locks: 2, hypotheses: 1,
  },
  symbols: ['XAUUSD'],
  strategies: ['london_breakout'],
  date_range: { start: 1_700_000_000_000, end: 1_700_100_000_000 },
  latest_run: null,
  latest_hypothesis: { id: 'hyp01', title: 'Hindari sesi Asia', latest_rev: 2, updated_at: 1_700_040_000_000 },
  items: {
    runs: [
      {
        id: 'run-ok', attached_at: 1_700_010_000_000, deleted: false, sealed: false, locked: false, legacy: true,
        kind: 'backtest', strategy: 'london_breakout', symbol: 'XAUUSD', timeframe: 'H1',
        start: 1_700_000_000_000, end: 1_700_050_000_000, created: 1_700_005_000_000,
        metrics: { trades: 42, net_profit: 320.5, win_rate: 55, profit_factor: 1.62, expectancy: 7.6, max_drawdown: 120, max_drawdown_percent: 1.2 },
        research_mode: 'explore', study_id: null, part: null, higher_timeframes: [],
      },
      {
        id: 'run-sealed', attached_at: 1_700_020_000_000, deleted: false, sealed: true, locked: true, legacy: false,
        kind: 'backtest', strategy: 'london_breakout', symbol: 'XAUUSD', timeframe: 'H1',
        start: 1_700_000_000_000, end: 1_700_200_000_000, created: 1_700_015_000_000,
        metrics: null, research_mode: 'locked', study_id: null, part: null, higher_timeframes: [],
      },
      {
        id: 'run-del', attached_at: 1_700_030_000_000, deleted: true, sealed: false, locked: true, legacy: false,
        kind: null, strategy: null, symbol: null, timeframe: null,
        start: null, end: null, created: null, metrics: null, research_mode: null, study_id: null, part: null, higher_timeframes: [],
      },
    ],
    experiments: [
      {
        id: 'exp-1', attached_at: 1_700_025_000_000, deleted: false, sealed: false, created: 1_700_025_000_000,
        status: 'succeeded', error: null, baseline_run_id: 'run-ok', variant_run_id: 'run-v2',
        change: { type: 'exclude', dimension: 'session', values: ['Tokyo'] },
        comparison: {
          verdict: 'better', reason: 'CI di atas nol',
          baseline: { trades: 40, expectancy: 5 }, variant: { trades: 35, expectancy: 9 },
          delta: { expectancy: 4.2 }, ci_expectancy_delta: { low: 1.1, high: 7.3, level: 0.95 },
        },
      },
    ],
    selection_studies: [
      {
        id: 'study-1', attached_at: 1_700_028_000_000, deleted: false, name: 'Seleksi Q1',
        status: 'locked', symbol: 'XAUUSD', strategy: 'london_breakout', timeframe: 'H1',
        seal_active: true, locked: { candidate: 2, params: { step: 8 }, at: 1_700_029_000_000 },
      },
    ],
    locks: [
      {
        run_id: 'run-del', strategy_sha256: 'abcdef1234567890', dataset_sha256: '1234567890abcdef',
        start: null, end: null, run_deleted: true, sealed: false, strategy: null, symbol: null, timeframe: null,
      },
    ],
  },
}

describe('project helpers', () => {
  const list = [
    sampleProject({ id: 'p1', name: 'London Breakout', status: 'active' }),
    sampleProject({ id: 'p2', name: 'Asia Fade', thesis: 'Mean reversion Tokyo', status: 'archived' }),
  ]
  it('sanitizes deleted project id from localStorage safely', () => {
    expect(sanitizeActiveProjectId('p1', list)).toBe('p1')
    expect(sanitizeActiveProjectId('deleted-id', list)).toBe('')
    expect(sanitizeActiveProjectId('', list)).toBe('')
  })
  it('filters projects by status and text query across name/thesis/goal', () => {
    expect(filterProjects(list, 'active', '').map((p) => p.id)).toEqual(['p1'])
    expect(filterProjects(list, 'all', 'tokyo').map((p) => p.id)).toEqual(['p2'])
    expect(filterProjects(list, 'paused', '')).toEqual([])
  })
  it('distinguishes HTTP 404 via HttpError for kill-switch graceful degradation', () => {
    const err = new HttpError(404, 'Fitur dimatikan')
    expect(err instanceof Error).toBe(true)
    expect(err.status).toBe(404)
  })
})

describe('ActiveProjectStrip', () => {
  it('renders nothing when no active project is chosen', () => {
    expect(renderToStaticMarkup(<ActiveProjectStrip project={null} onOpen={() => {}} onClear={() => {}} />)).toBe('')
  })
  it('shows ADHD focus strip with status, thesis, latest hypothesis and counts', () => {
    const project = sampleProject()
    const detail: ProjectDetail = { ...project, counts: sampleSummary.counts, summary: sampleSummary }
    const html = renderToStaticMarkup(
      <ActiveProjectStrip project={project} detail={detail} onOpen={() => {}} onClear={() => {}} />,
    )
    expect(html).toContain('data-testid="active-project-strip"')
    expect(html).toContain('Breakout London XAU')
    expect(html).toContain('Aktif')
    expect(html).toContain('Hindari sesi Asia (rev 2)')
    expect(html).toContain('3 run')
    expect(html).toContain('2 lock')
  })
})

describe('ProjectProgressView', () => {
  it('renders runs, experiments, selection studies and locks while respecting sealed/deleted badges', () => {
    const html = renderToStaticMarkup(
      <ProjectProgressView summary={sampleSummary} onOpenRun={() => {}} onDetachRun={() => {}} />,
    )
    expect(html).toContain('data-testid="project-progress"')
    expect(html.match(/data-testid="project-run-row"/g)).toHaveLength(3)
    expect(html).toContain('legacy')
    expect(html).toContain('tersegel')
    expect(html).toContain('disembunyikan')
    expect(html).toContain('terhapus')
    expect(html).toContain('run terhapus')
    expect(html).toContain('segel aktif')
    expect(html).toContain('Lebih baik')
    expect(html).toContain('Seleksi Q1')
    expect(html).toContain('abcdef1234')
  })
})

describe('HypothesisRevisionView & RevisionDiffView', () => {
  const note: HypothesisNote = {
    id: 'hyp01', project_id: 'proj001', title: 'Hindari sesi Asia',
    created_at: 1_700_000_000_000, updated_at: 1_700_040_000_000, latest_rev: 2, latest_revision: null,
  }
  const revs: HypothesisRevision[] = [
    { hypothesis_id: 'hyp01', rev: 1, created_at: 1_700_000_000_000, body: 'Baris A\nSL 1.5R', change_note: 'Awal', linked_run_id: null, linked_experiment_id: null },
    { hypothesis_id: 'hyp01', rev: 2, created_at: 1_700_040_000_000, body: 'Baris A\nSL 1.2R\nFilter Tokyo', change_note: 'Perketat SL', linked_run_id: 'run-ok', linked_experiment_id: null },
  ]
  const diff: RevisionDiff = {
    hypothesis_id: 'hyp01', project_id: 'proj001', title: note.title,
    from_rev: 1, to_rev: 2, from_created_at: revs[0].created_at, to_created_at: revs[1].created_at,
    changed: true,
    summary: { added_lines: 2, removed_lines: 1, unchanged_lines: 1 },
    lines: [
      { kind: 'equal', old_line: 1, new_line: 1, text: 'Baris A' },
      { kind: 'removed', old_line: 2, new_line: null, text: 'SL 1.5R' },
      { kind: 'added', old_line: null, new_line: 2, text: 'SL 1.2R' },
      { kind: 'added', old_line: null, new_line: 3, text: 'Filter Tokyo' },
    ],
    unified_diff: '--- rev 1\n+++ rev 2',
  }

  it('shows revision reader and structured added/removed/equal diff lines', () => {
    const html = renderToStaticMarkup(
      <HypothesisRevisionView
        note={note} revisions={revs} selectedRev={2} onSelectRev={() => {}}
        diff={diff} fromRev={1} toRev={2} onFromRev={() => {}} onToRev={() => {}}
      />,
    )
    expect(html).toContain('Hindari sesi Asia (rev 2)')
    expect(html).toContain('run:run-ok')
    expect(html).toContain('Filter Tokyo')
    expect(html.match(/data-testid="diff-line-added"/g)).toHaveLength(2)
    expect(html.match(/data-testid="diff-line-removed"/g)).toHaveLength(1)
    expect(html.match(/data-testid="diff-line-equal"/g)).toHaveLength(1)
    expect(html).toContain('+2')
    expect(html).toContain('-1')
  })

  it('shows clear no-change notice when comparing identical revisions', () => {
    const same: RevisionDiff = { ...diff, to_rev: 1, changed: false, summary: { added_lines: 0, removed_lines: 0, unchanged_lines: 2 }, lines: [] }
    const html = renderToStaticMarkup(<RevisionDiffView diff={same} />)
    expect(html).toContain('Tidak ada perubahan antara kedua revisi')
  })
})

describe('ProjectExportLinks', () => {
  it('links Markdown, Markdown+Diff and JSON exports for the project', () => {
    const html = renderToStaticMarkup(<ProjectExportLinks projectId="proj001" />)
    expect(html).toContain('/api/projects/proj001/export.md')
    expect(html).toContain('/api/projects/proj001/export.md?include_diff=true')
    expect(html).toContain('/api/projects/proj001/export.json')
    expect(api.projectExportUrl('proj001', 'json')).toBe('/api/projects/proj001/export.json')
  })
})
