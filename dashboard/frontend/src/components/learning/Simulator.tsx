import { useState } from 'react'
import { getAutosimComparison, getAutosimStatus, putSettings } from '../../lib/learningApi.ts'
import type { AutosimStatus, Ruleset } from '../../lib/learningApi.ts'
import { Card } from '../shared/Card'
import ErrorState from '../shared/ErrorState'
import { SkeletonCard } from '../shared/Skeleton'
import { SimulatorAnalyses, SimulatorPositions } from './SimulatorPositions.tsx'
import { SimulatorBacktest } from './SimulatorBacktest.tsx'
import { SimulatorSettings } from './SimulatorSettings.tsx'
import { SimulatorStats } from './SimulatorStats.tsx'
import {
  DIM, MUTED, buttonStyle, errorStyle, errorText, noteStyle, pnlColor, segButtonStyle, segGroupStyle, titleStyle, toggleStyle, useLoader,
} from './learningShared.ts'
import {
  RULESETS, RULESET_LABELS, comparisonView, excludedReasonLabel, fmtEquity, fmtTs, fmtUsdt,
} from './simulatorView.ts'
import type { ComparisonView } from './simulatorView.ts'

type View = 'now' | 'stats' | 'backtest' | 'settings'
const VIEWS: [View, string][] = [['now', '현황'], ['stats', '통계'], ['backtest', '과거 검증'], ['settings', '설정']]

// 시뮬레이터 — 규칙으로 자동 모의매매하고 그 성적을 쌓아 보는 곳 (실제 돈 없음)
export function Simulator() {
  const [ruleset, setRuleset] = useState<Ruleset>('1.0')
  const [view, setView] = useState<View>('now')
  const status = useLoader(getAutosimStatus)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div style={{ ...noteStyle, lineHeight: 1.6 }}>
        우리 규칙으로 계산한 모의 결과이며 투자 권유가 아닙니다. 실제 돈은 쓰지 않습니다. 화면의 시각은 모두 UTC입니다.
        <br />
        <b>1R</b> = 거래 한 건에서 잃기로 정한 금액(진입가에서 손절가까지의 거리). 성적은 R로 말합니다.
      </div>

      {status.error ? (
        <ErrorState error={status.error} onRetry={status.reload} />
      ) : !status.data ? (
        <SkeletonCard height={160} />
      ) : (
        <>
          {!status.data.enabled && <Notice />}
          <StatusCard status={status.data} ruleset={ruleset} onRuleset={setRuleset} onToggled={status.reload} />
        </>
      )}

      <ComparisonLine />

      <div role="group" aria-label="시뮬레이터 화면" style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {VIEWS.map(([key, label]) => (
          <button key={key} aria-pressed={view === key} onClick={() => setView(key)} style={toggleStyle(view === key)}>{label}</button>
        ))}
      </div>

      {view === 'now' && (
        <>
          <SimulatorPositions key={ruleset} ruleset={ruleset} />
          <SimulatorAnalyses key={`a${ruleset}`} ruleset={ruleset} />
        </>
      )}
      {view === 'stats' && <SimulatorStats key={ruleset} ruleset={ruleset} />}
      {view === 'backtest' && <SimulatorBacktest ruleset={ruleset} />}
      {view === 'settings' && <SimulatorSettings onSaved={status.reload} />}
    </div>
  )
}

// 켜기 전 안내 — 과거 검증 결과를 숨기지 않는다
function Notice() {
  return (
    <Card style={{ borderLeft: '3px solid var(--warn)' }}>
      <h3 style={titleStyle}>켜기 전에 알아 둘 것</h3>
      <ul style={{ margin: 0, paddingLeft: 18, color: 'var(--text-2)', fontSize: '0.82rem', lineHeight: 1.7 }}>
        <li>과거 데이터로 검증했을 때 두 규칙(1.0과 1.1) 모두 수수료·펀딩비를 낸 뒤에는 손해였습니다.</li>
        <li>그래서 이 시뮬레이터는 돈 버는 장치가 아니라, 앞으로 기록을 쌓아 두 규칙을 비교해 보려는 장치입니다.</li>
        <li>켜면 켠 시각 이후에 마감되는 봉부터 분석하고, 규칙 1.0과 1.1이 각자 가상 10,000 USDT로 나란히 모의 매매합니다.</li>
      </ul>
    </Card>
  )
}

function StatusCard({ status, ruleset, onRuleset, onToggled }: {
  status: AutosimStatus
  ruleset: Ruleset
  onRuleset: (r: Ruleset) => void
  onToggled: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const r = status.rulesets[ruleset]
  const { excluded } = status.symbols

  const toggle = async () => {
    const next = !status.enabled
    const message = next
      ? '켜면 지금부터 마감되는 봉을 분석해 모의 매매를 시작합니다(실제 돈은 쓰지 않습니다). 켤까요?'
      : '끄면 새 분석과 진입을 멈춥니다. 열린 포지션은 다시 켤 때 이어서 추적합니다. 끌까요?'
    if (!window.confirm(message)) return
    setBusy(true)
    setError(null)
    try {
      await putSettings({ autosim: { enabled: next } })
      onToggled()
    } catch (e) {
      setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 10, marginBottom: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <h3 style={{ ...titleStyle, margin: 0 }}>상태</h3>
          <span style={{ color: status.enabled ? 'var(--ok)' : DIM, fontWeight: 700, fontSize: '0.85rem' }}>
            {status.enabled ? '켜짐' : '꺼짐'}
          </span>
        </div>
        <button style={buttonStyle(!busy)} disabled={busy} onClick={toggle}>{status.enabled ? '끄기' : '켜기'}</button>
      </div>
      {error && <div style={{ ...errorStyle, marginBottom: 8 }}>{error}</div>}

      <div role="group" aria-label="규칙 선택" style={{ ...segGroupStyle, marginBottom: 12, flexWrap: 'wrap' }}>
        {RULESETS.map(v => (
          <button key={v} style={segButtonStyle(ruleset === v)} aria-pressed={ruleset === v} onClick={() => onRuleset(v)}>{RULESET_LABELS[v]}</button>
        ))}
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12 }}>
        <Stat label="자본 (USDT)" value={fmtEquity(r.equity)} />
        <Stat label="실현 손익 (비용 후)" value={fmtUsdt(r.realized_pnl)} color={pnlColor(r.realized_pnl)} />
        <Stat label="열린 포지션" value={`${r.open_positions}건`} />
        <Stat label="닫힌 거래" value={`${r.closed_positions}건`} />
        <Stat label="마지막으로 처리한 시각" value={r.clock === null ? '아직 없음' : fmtTs(r.clock)} />
      </div>

      {status.last_job && status.last_job.status === 'failed' && (
        <div style={{ ...errorStyle, marginTop: 10 }}>최근 시뮬레이터 실행이 실패했습니다: {status.last_job.reason ?? '원인 미상'} ({status.last_job.run_at.slice(0, 16).replace('T', ' ')} UTC)</div>
      )}
      <div style={{ ...noteStyle, marginTop: 10 }}>
        분석 대상: {status.symbols.eligible.length === 0 ? '없음' : status.symbols.eligible.join(', ')}
      </div>
      {excluded.length > 0 && (
        <ul style={{ ...noteStyle, margin: '4px 0 0', paddingLeft: 18 }}>
          {excluded.map(e => <li key={e.symbol}>{e.symbol}: 대상에서 빠짐 — {excludedReasonLabel(e.reason)}</li>)}
        </ul>
      )}
    </Card>
  )
}

function Stat({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div>
      <div style={{ color: DIM, fontSize: '0.76rem' }}>{label}</div>
      <div style={{ color: color ?? 'var(--text)', fontFamily: 'var(--font-mono)', fontSize: '1.15rem', fontWeight: 700, marginTop: 2 }}>{value}</div>
    </div>
  )
}

const COMPARE_COLORS: Record<ComparisonView['state'], string> = {
  waiting: 'var(--border-strong)', unknown: 'var(--border-strong)', higher: 'var(--ok)', lower: 'var(--danger)',
}

// 규칙 1.0과 1.1을 나란히 본 비교 — 기준을 채우기 전에는 남은 양만 보인다
function ComparisonLine() {
  const res = useLoader(getAutosimComparison)
  if (res.error) return <ErrorState error={res.error} onRetry={res.reload} />
  if (!res.data) return <SkeletonCard height={90} />
  const view = comparisonView(res.data)
  return (
    <Card style={{ borderLeft: `3px solid ${COMPARE_COLORS[view.state]}` }}>
      <div style={{ color: DIM, fontSize: '0.76rem' }}>규칙 1.0과 1.1 비교 (8주가 지나고 두 규칙 모두 닫힌 거래가 100건 이상일 때 처음 판단합니다)</div>
      <div style={{ color: 'var(--text)', fontWeight: 700, fontSize: '0.95rem', margin: '4px 0' }}>{view.headline}</div>
      {view.lines.map(line => <div key={line} style={{ color: MUTED, fontSize: '0.78rem' }}>{line}</div>)}
    </Card>
  )
}
