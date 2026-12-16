// 시뮬레이터 화면의 표시용 순수 함수 — 영어 코드(판정·사유·플래그·관점)를 쉬운 한국어로, 숫자를 보기 좋게
// 스펙: docs/plans/learning-autosim-phase1-spec-2026-12-10.md 13절
import type {
  AutosimAnalysisRow, AutosimBacktestDetail, AutosimCell, AutosimComparison, AutosimSignal, AutosimStatsTable,
  BacktestProgress, BacktestStatus, Ruleset,
} from '../../lib/learningApi.ts'

export const RULESETS: Ruleset[] = ['1.0', '1.1']

export const RULESET_LABELS: Record<Ruleset, string> = {
  '1.0': '규칙 1.0 (기본)',
  '1.1': '규칙 1.1 (본전 이동가를 더 멀리)',
}

export const SIDE_LABELS: Record<string, string> = { LONG: '롱', SHORT: '숏', NEUTRAL: '관망' }

const VERDICT_LABELS: Record<string, string> = {
  hit: '익절',
  even: '일부 익절 후 본전',
  miss: '손절',
  liquidated: '강제 청산',
  expired: '시간 초과 청산',
  open: '진행 중',
}

export function verdictLabel(verdict: string | null, detail: string | null): string {
  if (verdict === null) return '—'
  const base = VERDICT_LABELS[verdict] ?? verdict
  return verdict === 'hit' && detail === 'TP2' ? `${base} (목표가 2까지)` : base
}

const SKIP_LABELS: Record<string, string> = {
  insufficient_bars: '봉이 모자라 분석하지 않음',
  no_stop: '손절로 쓸 가격이 없어 건너뜀',
  low_rr: '기대 이익이 위험보다 작아 건너뜀',
  position_open: '같은 종목·봉에 이미 열린 포지션이 있어 건너뜀',
  no_margin: '쓸 수 있는 현금이 모자라 건너뜀',
}

export type OutcomeTone = 'trade' | 'watch' | 'skip'

// 분석 한 건의 결과: 진입했는지, 관망인지, 계획을 못 만들어 건너뛰었는지
export function analysisOutcome(a: Pick<AutosimAnalysisRow, 'side' | 'skip_reason' | 'position_id'>): { text: string; tone: OutcomeTone } {
  if (a.skip_reason) return { text: SKIP_LABELS[a.skip_reason] ?? a.skip_reason, tone: 'skip' }
  if (a.position_id !== null) return { text: '모의 진입', tone: 'trade' }
  return { text: '관망 (점수가 중립 구간)', tone: 'watch' }
}

const FLAG_LABELS: Record<string, string> = {
  partial: '2차 진입 없이 1차만 체결',
  ambiguous: '한 봉 안의 순서를 알 수 없어 손절을 먼저 처리',
  funding_missing: '펀딩비 기록 없음',
  size_capped: '현금이 모자라 수량을 줄임',
  untracked: '추적 목록에서 빠져 정리됨',
}

export const flagLabels = (flags: string[] | null): string[] => (flags ?? []).map(f => FLAG_LABELS[f] ?? f)

const EVENT_LABELS: Record<string, string> = {
  entry_a: '1차 진입 (A)',
  entry_b: '2차 진입 (B)',
  risk_free: '본전 이동가 도달 (일부 청산, 손절선을 본전으로)',
  tp1: '목표가 1 도달',
  tp2: '목표가 2 도달',
  stop: '손절',
  breakeven: '본전 청산',
  liquidation: '강제 청산',
  expired: '시간 초과 청산',
  funding: '펀딩비',
}

export const eventLabel = (kind: string): string => EVENT_LABELS[kind] ?? kind

export const PERSPECTIVE_LABELS: Record<string, string> = {
  htf_ltf: '큰 흐름과 작은 흐름',
  onchain: '파생 시장 지표',
  vpa: '거래량과 가격',
  ict: 'ICT (추세)',
  wyckoff: '와이코프',
  safety: '안전도',
}

export const PERSPECTIVES = Object.keys(PERSPECTIVE_LABELS)

export const perspectiveLabel = (name: string): string => PERSPECTIVE_LABELS[name] ?? name

const MISSING_LABELS: Record<string, string> = {
  'onchain.zp20': '가격 변화',
  'onchain.zcf20': '체결 매수·매도 차이',
  'onchain.fr': '펀딩비',
  'onchain.zoi20': '미결제약정 변화',
  'onchain.c_x_o': '체결 차이×미결제약정',
  'onchain.lsr_c20': '롱숏 비율 변화',
  'safety.mcap': '시가총액',
  'htf_ltf.htf': '상위 봉 자료',
  'ict.htf': '상위 봉 자료',
}

// 누락 입력: "관점.항목" 코드를 "관점 · 항목"으로
export function missingLabel(code: string): string {
  const [perspective] = code.split('.')
  const item = MISSING_LABELS[code]
  return item ? `${perspectiveLabel(perspective)} · ${item}` : code
}

const ONCHAIN_SIGNAL_LABELS: Record<string, string> = {
  zp20: '가격 변화', zcf20: '체결 매수·매도 차이', fr: '펀딩비', zoi20: '미결제약정 변화',
  c_x_o: '체결 차이×미결제약정', lsr_c20: '롱숏 비율 변화',
}

// 신호 문장: 서버 문장은 대부분 한국어지만 파생 지표는 항목 코드로 시작하고 HTF/LTF 약어가 섞여 있다
export function signalText(perspective: string, s: AutosimSignal): string {
  let text = s.text
  if (perspective === 'onchain' && ONCHAIN_SIGNAL_LABELS[s.code] && text.startsWith(s.code)) {
    text = `${ONCHAIN_SIGNAL_LABELS[s.code]}${text.slice(s.code.length)}`
  }
  return text.replaceAll('HTF', '상위 봉').replaceAll('LTF', '이 봉')
}

const EXCLUDED_LABELS: Record<string, string> = {
  backfill_pending: '과거 봉을 받는 중',
  backfill_failed: '과거 봉 받기 실패',
  no_futures: '선물 자료가 없음 (선물 미상장이거나 아직 수집 전)',
}

export const excludedReasonLabel = (reason: string): string => EXCLUDED_LABELS[reason] ?? reason

// ── 숫자·시각 ──

export const fmtR = (v: number | null | undefined): string => (v == null ? '—' : `${v >= 0 ? '+' : ''}${v.toFixed(2)}R`)
export const fmtUsdt = (v: number | null | undefined): string => (v == null ? '—' : `${v >= 0 ? '+' : ''}${v.toFixed(2)}`)
export const fmtEquity = (v: number): string => v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export const fmtScore = (v: number | null | undefined): string => (v == null ? '—' : v.toFixed(1))
export const fmtRate = (v: number | null | undefined): string => (v == null ? '—' : `${(v * 100).toFixed(1)}%`)

// epoch ms(UTC) → "YYYY-MM-DD HH:mm" (UTC 표기는 화면 머리말에서 한 번 알린다)
export function fmtTs(ms: number | null | undefined): string {
  if (ms == null) return '—'
  const iso = new Date(ms).toISOString()
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)}`
}

// ── 통계 표 ──

export const MIN_SAMPLE = 30

export interface StatsRow { label: string; cell: AutosimCell }
export interface StatsSection { title: string; rows: StatsRow[] }

const INTERVAL_NAMES: Record<string, string> = { '1h': '1시간봉', '4h': '4시간봉', '1d': '일봉' }
const INPUT_NAMES: Record<string, string> = { complete: '입력이 모두 있음', missing: '일부 입력이 없음' }

// 통계 응답을 화면 표의 묶음(제목 + 칸 목록)으로. 거래가 없는 묶음도 칸은 그대로 둔다
export function statsSections(stats: AutosimStatsTable): StatsSection[] {
  const sections: StatsSection[] = [
    { title: '전체', rows: [{ label: '전체', cell: stats.overall }] },
    { title: '봉별', rows: Object.entries(stats.by_interval).map(([k, cell]) => ({ label: INTERVAL_NAMES[k] ?? k, cell })) },
    { title: '방향별', rows: Object.entries(stats.by_side).map(([k, cell]) => ({ label: SIDE_LABELS[k] ?? k, cell })) },
    { title: '총점 구간별', rows: Object.entries(stats.by_total).map(([label, cell]) => ({ label, cell })) },
    { title: '규칙별', rows: Object.entries(stats.by_ruleset).map(([k, cell]) => ({ label: `규칙 ${k}`, cell })) },
    {
      title: '관점별 (그 관점이 거래 방향을 지지했는가)',
      rows: Object.entries(stats.by_perspective).flatMap(([name, c]) => [
        { label: `${perspectiveLabel(name)} · 지지`, cell: c.support },
        { label: `${perspectiveLabel(name)} · 반대나 중립`, cell: c.oppose },
      ]),
    },
    { title: '입력 자료', rows: Object.entries(stats.by_input).map(([k, cell]) => ({ label: INPUT_NAMES[k] ?? k, cell })) },
  ]
  return sections.filter(s => s.rows.length > 0)
}

// 거래가 하나도 없는 통계인가 (빈 상태 안내용)
export const isEmptyStats = (stats: AutosimStatsTable): boolean => stats.overall.n === 0

export const sampleNote = (cell: AutosimCell): string | null =>
  cell.n === 0 ? '거래 없음' : cell.small_sample ? `표본 부족 (${MIN_SAMPLE}건 미만)` : null

export const BASELINE_LABELS: Record<string, string> = {
  always_long: '항상 롱 (점수와 무관하게 롱 계획만 실행)',
  always_short: '항상 숏 (점수와 무관하게 숏 계획만 실행)',
}

export function baselineRows(stats: AutosimStatsTable): StatsRow[] {
  return Object.entries(stats.baselines ?? {}).map(([k, b]) => ({ label: BASELINE_LABELS[k] ?? k, cell: b.overall }))
}

// ── 규칙 비교 줄 ──

export interface ComparisonView {
  state: 'waiting' | 'unknown' | 'higher' | 'lower'
  headline: string
  lines: string[]
}

// 판단 기준(8주, 두 규칙 모두 100건)을 채우기 전에는 차이를 보여 주지 않고 남은 양만 알린다
export function comparisonView(c: AutosimComparison): ComparisonView {
  const progress = [
    `지난 ${c.weeks}주 / 필요 ${c.min_weeks}주`,
    `닫힌 거래 규칙 1.0 ${c.trades['1.0']}건, 규칙 1.1 ${c.trades['1.1']}건 / 각각 필요 ${c.min_trades}건`,
  ]
  if (!c.ready || c.diff === null || c.ci95 === null || c.conclusion === null) {
    const left: string[] = []
    if (c.remaining_weeks > 0) left.push(`${c.remaining_weeks}주`)
    for (const v of RULESETS) if (c.remaining_trades[v] > 0) left.push(`규칙 ${v} ${c.remaining_trades[v]}건`)
    return { state: 'waiting', headline: '아직 판단할 수 없음', lines: [...progress, ...(left.length ? [`남은 양: ${left.join(', ')}`] : [])] }
  }
  const range = `95% 구간 ${fmtR(c.ci95[0])} ~ ${fmtR(c.ci95[1])}`
  const detail = `규칙 1.1 − 규칙 1.0 평균 R(비용 후) 차이 ${fmtR(c.diff)}, ${range}`
  const headline = {
    unknown: '차이를 알 수 없음 (구간이 0을 포함)',
    higher: '규칙 1.1이 규칙 1.0보다 높음',
    lower: '규칙 1.1이 규칙 1.0보다 낮음',
  }[c.conclusion]
  return { state: c.conclusion, headline, lines: [detail, ...progress] }
}

// ── 과거 검증 ──

const BACKTEST_STATUS_LABELS: Record<BacktestStatus, string> = {
  running: '진행 중', done: '완료', failed: '실패', interrupted: '중단됨 (서버가 다시 시작됨)',
}

export const backtestStatusLabel = (s: BacktestStatus): string => BACKTEST_STATUS_LABELS[s] ?? s

// 진행률 0~100 (전체 크기를 아직 모르면 null)
export function progressPercent(p: BacktestProgress | null): number | null {
  if (!p || !p.total) return null
  return Math.min(100, Math.round((p.done / p.total) * 100))
}

// 폴링을 이어 가야 하는가
export const isBacktestRunning = (d: Pick<AutosimBacktestDetail, 'status'> | null): boolean => d?.status === 'running'

export const BACKTEST_DAY_CHOICES: { days: number | null; label: string }[] = [
  { days: 30, label: '최근 30일' },
  { days: 90, label: '최근 90일' },
  { days: 365, label: '최근 1년' },
  { days: null, label: '기본 범위 (1시간봉 2년, 4시간봉 4년, 일봉 전체)' },
]
