import assert from 'node:assert/strict'
import {
  analysisOutcome, backtestStatusLabel, baselineRows, comparisonView, eventLabel, excludedReasonLabel, flagLabels,
  fmtR, fmtTs, fmtUsdt, isBacktestRunning, isEmptyStats, missingLabel, progressPercent, sampleNote, signalText,
  statsSections, verdictLabel,
} from '../src/components/learning/simulatorView.ts'
import type { AutosimCell, AutosimComparison, AutosimStatsTable } from '../src/lib/learningApi.ts'

// 판정: 영어 코드 대신 한국어, TP2까지 간 익절은 따로 표시
assert.equal(verdictLabel('hit', 'TP1'), '익절')
assert.equal(verdictLabel('hit', 'TP2'), '익절 (목표가 2까지)')
assert.equal(verdictLabel('even', null), '일부 익절 후 본전')
assert.equal(verdictLabel('miss', null), '손절')
assert.equal(verdictLabel('liquidated', null), '강제 청산')
assert.equal(verdictLabel('expired', null), '시간 초과 청산')
assert.equal(verdictLabel('open', null), '진행 중')
assert.equal(verdictLabel(null, null), '—')

// 분석 결과: 건너뜀 사유 5가지, 관망, 진입
for (const code of ['insufficient_bars', 'no_stop', 'low_rr', 'position_open', 'no_margin']) {
  const o = analysisOutcome({ side: 'LONG', skip_reason: code, position_id: null })
  assert.equal(o.tone, 'skip')
  assert.ok(!/[a-z_]{4,}/.test(o.text), `${code}가 영어로 보임: ${o.text}`)
}
assert.deepEqual(analysisOutcome({ side: 'NEUTRAL', skip_reason: null, position_id: null }), { text: '관망 (점수가 중립 구간)', tone: 'watch' })
assert.deepEqual(analysisOutcome({ side: 'LONG', skip_reason: null, position_id: 7 }), { text: '모의 진입', tone: 'trade' })

// 플래그·사건·누락·신호
assert.deepEqual(flagLabels(['partial', 'ambiguous', 'unknown_flag']), [
  '2차 진입 없이 1차만 체결', '한 봉 안의 순서를 알 수 없어 손절을 먼저 처리', 'unknown_flag'])
assert.deepEqual(flagLabels(null), [])
assert.equal(eventLabel('entry_a'), '1차 진입 (A)')
assert.equal(eventLabel('funding'), '펀딩비')
assert.equal(missingLabel('onchain.zoi20'), '파생 시장 지표 · 미결제약정 변화')
assert.equal(missingLabel('safety.mcap'), '안전도 · 시가총액')
assert.equal(missingLabel('foo.bar'), 'foo.bar')
assert.equal(signalText('onchain', { code: 'fr', pts: -1, text: 'fr +0.50' }), '펀딩비 +0.50')
assert.equal(signalText('htf_ltf', { code: 'htf_slope', pts: 3, text: 'HTF EMA20 기울기 +0.40' }), '상위 봉 EMA20 기울기 +0.40')
assert.equal(excludedReasonLabel('no_futures'), '선물 자료가 없음 (선물 미상장이거나 아직 수집 전)')
assert.equal(excludedReasonLabel('backfill_pending'), '과거 봉을 받는 중')

// 숫자·시각
assert.equal(fmtR(0.456), '+0.46R')
assert.equal(fmtR(-1), '-1.00R')
assert.equal(fmtR(null), '—')
assert.equal(fmtUsdt(12.3456), '+12.35')
assert.equal(fmtUsdt(-0.5), '-0.50')
assert.equal(fmtTs(Date.UTC(2026, 11, 16, 3, 0)), '2026-12-16 03:00')
assert.equal(fmtTs(null), '—')

// 통계: 묶음 구성, 표본 부족, 빈 통계
const cell = (n: number, avg: number | null = 0.1): AutosimCell => ({
  n, wins: 0, losses: 0, win_rate: null, avg_r: n ? avg : null, median_r: null, avg_r_gross: null, ambiguous_rate: null, small_sample: n < 30,
})
const stats: AutosimStatsTable = {
  overall: cell(40),
  by_interval: { '1h': cell(30), '4h': cell(10), '1d': cell(0) },
  by_side: { LONG: cell(25), SHORT: cell(15) },
  by_total: { '≤30': cell(0), '60~70': cell(5) },
  by_ruleset: { '1.0': cell(40) },
  by_perspective: { htf_ltf: { support: cell(20), oppose: cell(20) } },
  by_input: { complete: cell(10), missing: cell(30) },
  baselines: { always_long: { overall: cell(100, -0.05), by_interval: {} } },
}
const sections = statsSections(stats)
assert.deepEqual(sections.map(s => s.title), ['전체', '봉별', '방향별', '총점 구간별', '규칙별', '관점별 (그 관점이 거래 방향을 지지했는가)', '입력 자료'])
assert.deepEqual(sections[1].rows.map(r => r.label), ['1시간봉', '4시간봉', '일봉'])
assert.deepEqual(sections[2].rows.map(r => r.label), ['롱', '숏'])
assert.deepEqual(sections[5].rows.map(r => r.label), ['큰 흐름과 작은 흐름 · 지지', '큰 흐름과 작은 흐름 · 반대나 중립'])
assert.equal(sampleNote(cell(0)), '거래 없음')
assert.equal(sampleNote(cell(29)), '표본 부족 (30건 미만)')
assert.equal(sampleNote(cell(30)), null)
assert.equal(isEmptyStats(stats), false)
assert.equal(isEmptyStats({ ...stats, overall: cell(0) }), true)
assert.deepEqual(baselineRows(stats).map(r => r.label), ['항상 롱 (점수와 무관하게 롱 계획만 실행)'])
assert.deepEqual(baselineRows({ ...stats, baselines: undefined }), [])

// 규칙 비교: 기준 미달이면 차이를 숨기고 남은 양만
const base: AutosimComparison = {
  min_weeks: 8, min_trades: 100, weeks: 3, trades: { '1.0': 40, '1.1': 100 }, remaining_weeks: 5,
  remaining_trades: { '1.0': 60, '1.1': 0 }, ready: false, diff: null, ci95: null, conclusion: null, by_interval: null, started_at: 1,
}
const waiting = comparisonView(base)
assert.equal(waiting.state, 'waiting')
assert.equal(waiting.headline, '아직 판단할 수 없음')
assert.ok(waiting.lines.some(l => l === '남은 양: 5주, 규칙 1.0 60건'))
assert.ok(!waiting.lines.some(l => l.includes('차이')))
// 서버가 ready=false인데 값이 와도 숨긴다
assert.equal(comparisonView({ ...base, diff: 0.3, ci95: [0.1, 0.5], conclusion: 'higher' }).state, 'waiting')
const ready = { ...base, ready: true, weeks: 9, remaining_weeks: 0, trades: { '1.0': 120, '1.1': 130 }, remaining_trades: { '1.0': 0, '1.1': 0 } }
const unknown = comparisonView({ ...ready, diff: 0.05, ci95: [-0.1, 0.2], conclusion: 'unknown' })
assert.equal(unknown.state, 'unknown')
assert.equal(unknown.headline, '차이를 알 수 없음 (구간이 0을 포함)')
assert.ok(unknown.lines[0].includes('+0.05R') && unknown.lines[0].includes('-0.10R ~ +0.20R'))
assert.equal(comparisonView({ ...ready, diff: 0.3, ci95: [0.1, 0.5], conclusion: 'higher' }).headline, '규칙 1.1이 규칙 1.0보다 높음')
assert.equal(comparisonView({ ...ready, diff: -0.3, ci95: [-0.5, -0.1], conclusion: 'lower' }).headline, '규칙 1.1이 규칙 1.0보다 낮음')

// 과거 검증 상태
assert.equal(backtestStatusLabel('interrupted'), '중단됨 (서버가 다시 시작됨)')
assert.equal(backtestStatusLabel('done'), '완료')
assert.equal(progressPercent({ status: 'running', done: 50, total: 200, error: null }), 25)
assert.equal(progressPercent({ status: 'running', done: 0, total: null, error: null }), null)
assert.equal(progressPercent({ status: 'running', done: 5, total: 0, error: null }), null)
assert.equal(progressPercent(null), null)
assert.equal(isBacktestRunning({ status: 'running' }), true)
assert.equal(isBacktestRunning({ status: 'interrupted' }), false)
assert.equal(isBacktestRunning(null), false)

console.log('simulatorView ok')
