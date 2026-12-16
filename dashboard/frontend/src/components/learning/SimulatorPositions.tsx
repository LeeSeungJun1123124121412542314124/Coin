import { useCallback, useState } from 'react'
import { getAutosimAnalyses, getAutosimPosition, getAutosimPositions } from '../../lib/learningApi.ts'
import type {
  AutosimAnalysisRow, AutosimInterval, AutosimPositionDetail, AutosimPositionRow, Ruleset,
} from '../../lib/learningApi.ts'
import { Card } from '../shared/Card'
import ErrorState from '../shared/ErrorState'
import { SkeletonCard } from '../shared/Skeleton'
import {
  DIM, MUTED, fmtPrice, noteStyle, pnlColor, segButtonStyle, segGroupStyle, tdStyle, thStyle, titleStyle, useLoader,
} from './learningShared.ts'
import {
  PERSPECTIVES, SIDE_LABELS, analysisOutcome, eventLabel, flagLabels, fmtR, fmtScore, fmtTs, fmtUsdt, missingLabel,
  perspectiveLabel, signalText, verdictLabel,
} from './simulatorView.ts'

const TABLE = { width: '100%', borderCollapse: 'collapse', fontSize: '0.78rem' } as const
const HEAD_ROW = { color: DIM, textAlign: 'right', borderBottom: '1px solid var(--line)', whiteSpace: 'nowrap' } as const
const BODY_ROW = { textAlign: 'right', borderBottom: '1px solid var(--line)' } as const
const left = { textAlign: 'left' } as const
const INTERVAL_NAMES: Record<string, string> = { '1h': '1시간', '4h': '4시간', '1d': '일봉' }

// 포지션 표(열림/종료) + 선택한 포지션의 상세
export function SimulatorPositions({ ruleset }: { ruleset: Ruleset }) {
  const [status, setStatus] = useState<'open' | 'closed'>('open')
  const [selected, setSelected] = useState<number | null>(null)
  const load = useCallback(() => getAutosimPositions(ruleset, status), [ruleset, status])
  const positions = useLoader(load)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <Card>
        <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 12 }}>
          <h3 style={{ ...titleStyle, margin: 0 }}>모의 포지션</h3>
          <div role="group" aria-label="포지션 상태" style={segGroupStyle}>
            {(['open', 'closed'] as const).map(s => (
              <button key={s} style={segButtonStyle(status === s)} onClick={() => { setStatus(s); setSelected(null) }}>
                {s === 'open' ? '열림' : '종료'}
              </button>
            ))}
          </div>
        </div>
        {positions.error ? (
          <ErrorState error={positions.error} onRetry={positions.reload} />
        ) : !positions.data ? (
          <SkeletonCard height={120} />
        ) : positions.data.items.length === 0 ? (
          <div style={noteStyle}>
            {status === 'open' ? '열린 포지션이 없습니다.' : '종료된 포지션이 없습니다.'}
            {' '}시뮬레이터를 켠 뒤 봉이 마감되고 규칙이 진입 신호를 내면 여기에 쌓입니다.
          </div>
        ) : (
          <>
            <PositionTable rows={positions.data.items} selected={selected} onSelect={setSelected} />
            <div style={{ ...noteStyle, marginTop: 8 }}>
              최근 {positions.data.items.length}건{positions.data.total > positions.data.items.length ? ` (전체 ${positions.data.total}건)` : ''}.
              행을 누르면 상세가 아래에 열립니다. 시각은 UTC입니다.
            </div>
          </>
        )}
      </Card>
      {selected !== null && <PositionDetailCard key={selected} id={selected} />}
    </div>
  )
}

function PositionTable({ rows, selected, onSelect }: {
  rows: AutosimPositionRow[]
  selected: number | null
  onSelect: (id: number | null) => void
}) {
  return (
    <div className="table-scroll">
      <table style={{ ...TABLE, minWidth: 760 }}>
        <thead>
          <tr style={HEAD_ROW}>
            <th style={{ ...thStyle, ...left }}>진입·종료 시각</th>
            <th style={{ ...thStyle, ...left }}>종목</th>
            <th style={{ ...thStyle, ...left }}>봉</th>
            <th style={{ ...thStyle, ...left }}>방향</th>
            <th style={thStyle}>총점</th>
            <th style={{ ...thStyle, ...left }}>상태·판정</th>
            <th style={thStyle}>R (비용 후)</th>
            <th style={thStyle}>{rows[0].status === 'open' ? '확정 손익, 평가 손익 제외 (USDT)' : '손익 (USDT)'}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(r => {
            const active = r.id === selected
            return (
              <tr
                key={r.id}
                onClick={() => onSelect(active ? null : r.id)}
                aria-selected={active}
                style={{ ...BODY_ROW, cursor: 'pointer', background: active ? 'var(--bg-inset)' : undefined }}
              >
                <td style={{ ...tdStyle, ...left, whiteSpace: 'nowrap' }}>{fmtTs(r.closed_at ?? r.opened_at)}</td>
                <td style={{ ...tdStyle, ...left, color: 'var(--text)', fontWeight: 600 }}>{r.symbol}</td>
                <td style={{ ...tdStyle, ...left }}>{INTERVAL_NAMES[r.interval] ?? r.interval}</td>
                <td style={{ ...tdStyle, ...left }}>{SIDE_LABELS[r.side] ?? r.side}</td>
                <td style={tdStyle}>{fmtScore(r.total)}</td>
                <td style={{ ...tdStyle, ...left }}>{r.status === 'open' ? '진행 중' : verdictLabel(r.verdict, r.detail)}</td>
                <td style={{ ...tdStyle, color: pnlColor(r.r_net) }}>{fmtR(r.r_net)}</td>
                <td style={{ ...tdStyle, color: pnlColor(r.pnl_net) }}>{fmtUsdt(r.pnl_net)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function PositionDetailCard({ id }: { id: number }) {
  const load = useCallback(() => getAutosimPosition(id), [id])
  const detail = useLoader(load)
  if (detail.error) return <Card><ErrorState error={detail.error} onRetry={detail.reload} /></Card>
  if (!detail.data) return <SkeletonCard height={200} />
  return <PositionDetail d={detail.data} />
}

function PositionDetail({ d }: { d: AutosimPositionDetail }) {
  const p = d.position
  const a = d.analysis
  const flags = flagLabels(p.flags)
  return (
    <Card>
      <h3 style={{ ...titleStyle, marginBottom: 6 }}>
        #{p.id} {p.symbol} {INTERVAL_NAMES[p.interval] ?? p.interval} {SIDE_LABELS[p.side] ?? p.side}
        <span style={{ color: MUTED, fontWeight: 500, marginLeft: 10 }}>
          {p.status === 'open' ? '진행 중' : verdictLabel(p.verdict, p.detail)}
        </span>
      </h3>
      <div style={{ ...noteStyle, marginBottom: 12 }}>
        진입 {fmtTs(p.opened_at)}{p.closed_at !== null && ` · 종료 ${fmtTs(p.closed_at)}`} · 레버리지 {p.leverage}배 · 증거금 {p.margin.toFixed(2)} USDT · 강제 청산가 {fmtPrice(p.liq_price)}
      </div>
      {flags.length > 0 && (
        <ul style={{ margin: '0 0 12px', paddingLeft: 18, color: 'var(--warn-text)', fontSize: '0.78rem' }}>
          {flags.map(f => <li key={f}>{f}</li>)}
        </ul>
      )}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 20 }}>
        <div>
          {a ? <ScoreList a={a} /> : <div style={noteStyle}>분석 기록이 없습니다.</div>}
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {a?.plan && <PlanTable plan={a.plan} />}
          <CostSummary p={p} />
        </div>
      </div>
      <EventTable events={d.events} />
    </Card>
  )
}

function ScoreList({ a }: { a: NonNullable<AutosimPositionDetail['analysis']> }) {
  return (
    <div>
      <div style={{ color: DIM, fontSize: '0.78rem', marginBottom: 6 }}>
        관점 점수 (50이 중립, 높을수록 롱 쪽) · 총점 {fmtScore(a.total)}
      </div>
      {PERSPECTIVES.filter(name => a.scores?.[name] !== undefined).map(name => (
        <div key={name} style={{ marginBottom: 8, fontSize: '0.8rem' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', color: 'var(--text)' }}>
            <span>{perspectiveLabel(name)}</span>
            <b>{a.scores?.[name]}</b>
          </div>
          <ul style={{ margin: '2px 0 0', paddingLeft: 18, color: MUTED, fontSize: '0.76rem' }}>
            {(a.signals?.[name] ?? []).map(s => (
              <li key={s.code}>{signalText(name, s)} <span style={{ color: DIM }}>({s.pts > 0 ? '+' : ''}{s.pts}점)</span></li>
            ))}
          </ul>
        </div>
      ))}
      {(a.missing ?? []).length > 0 && (
        <div style={{ ...noteStyle, marginTop: 4 }}>
          없었던 입력(점수에는 0으로 반영): {(a.missing ?? []).map(missingLabel).join(', ')}
        </div>
      )}
    </div>
  )
}

function PlanTable({ plan }: { plan: NonNullable<NonNullable<AutosimPositionDetail['analysis']>['plan']> }) {
  const rows: [string, string][] = [
    ['1차 진입 (A, 30%)', fmtPrice(plan.entry_a)],
    ['2차 진입 (B, 70%)', plan.entry_b === null ? '없음 (A에 100%)' : fmtPrice(plan.entry_b)],
    ['평균 진입가', fmtPrice(plan.avg_entry)],
    ['손절가', fmtPrice(plan.stop)],
    ['1R (손절까지의 거리)', fmtPrice(plan.risk)],
    ['본전 이동가', fmtPrice(plan.risk_free)],
    ['목표가 1', fmtPrice(plan.tp1)],
    ['목표가 2', plan.tp2 === null ? '없음' : fmtPrice(plan.tp2)],
    ['손익비', plan.rr.toFixed(2)],
  ]
  return (
    <div>
      <div style={{ color: DIM, fontSize: '0.78rem', marginBottom: 6 }}>계획 가격 (1R = 이 거래에서 잃기로 정한 금액에 해당하는 가격 거리)</div>
      <table style={TABLE}>
        <tbody>
          {rows.map(([k, v]) => (
            <tr key={k} style={BODY_ROW}>
              <td style={{ ...tdStyle, ...left }}>{k}</td>
              <td style={{ ...tdStyle, color: 'var(--text)' }}>{v}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function CostSummary({ p }: { p: AutosimPositionDetail['position'] }) {
  const rows: [string, string, string | undefined][] = [
    ['손익 (수수료·펀딩비 전)', fmtUsdt(p.gross_pnl), pnlColor(p.gross_pnl)],
    ['수수료', `-${p.fees.toFixed(4)}`, undefined],
    ['펀딩비', fmtUsdt(p.funding), pnlColor(p.funding)],
    ['손익 (비용 후)', fmtUsdt(p.pnl_net), pnlColor(p.pnl_net)],
    ['R (비용 전 → 후)', `${fmtR(p.r_gross)} → ${fmtR(p.r_net)}`, pnlColor(p.r_net)],
  ]
  return (
    <div>
      <div style={{ color: DIM, fontSize: '0.78rem', marginBottom: 6 }}>{p.status === 'open' ? '지금까지 확정된 손익과 비용, 평가 손익 제외 (USDT)' : '손익과 비용 (USDT)'}</div>
      <table style={TABLE}>
        <tbody>
          {rows.map(([k, v, color]) => (
            <tr key={k} style={BODY_ROW}>
              <td style={{ ...tdStyle, ...left }}>{k}</td>
              <td style={{ ...tdStyle, color: color ?? 'var(--text)' }}>{v}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function EventTable({ events }: { events: AutosimPositionDetail['events'] }) {
  return (
    <div style={{ marginTop: 16 }}>
      <div style={{ color: DIM, fontSize: '0.78rem', marginBottom: 6 }}>사건 타임라인</div>
      <div className="table-scroll">
        <table style={{ ...TABLE, minWidth: 560 }}>
          <thead>
            <tr style={HEAD_ROW}>
              <th style={{ ...thStyle, ...left }}>시각</th>
              <th style={{ ...thStyle, ...left }}>사건</th>
              <th style={thStyle}>가격</th>
              <th style={thStyle}>수량</th>
              <th style={thStyle}>수수료</th>
              <th style={thStyle}>손익</th>
            </tr>
          </thead>
          <tbody>
            {events.map(e => (
              <tr key={e.id} style={BODY_ROW}>
                <td style={{ ...tdStyle, ...left, whiteSpace: 'nowrap' }}>{fmtTs(e.ts)}</td>
                <td style={{ ...tdStyle, ...left, color: 'var(--text)' }}>{eventLabel(e.kind)}</td>
                <td style={tdStyle}>{fmtPrice(e.price)}</td>
                <td style={tdStyle}>{e.qty === null ? '—' : e.qty.toFixed(4)}</td>
                <td style={tdStyle}>{e.fee ? e.fee.toFixed(4) : '—'}</td>
                <td style={{ ...tdStyle, color: pnlColor(e.pnl) }}>{e.pnl ? fmtUsdt(e.pnl) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// 최근 분석 — 관망과 건너뜀도 이유와 함께 보여 준다
export function SimulatorAnalyses({ ruleset }: { ruleset: Ruleset }) {
  const [interval, setInterval] = useState<AutosimInterval | null>(null)
  const load = useCallback(() => getAutosimAnalyses(ruleset, interval), [ruleset, interval])
  const analyses = useLoader(load)
  return (
    <Card>
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 12 }}>
        <h3 style={{ ...titleStyle, margin: 0 }}>최근 분석</h3>
        <div role="group" aria-label="분석 봉" style={segGroupStyle}>
          {([null, '1h', '4h', '1d'] as const).map(iv => (
            <button key={iv ?? 'all'} style={segButtonStyle(interval === iv)} onClick={() => setInterval(iv)}>
              {iv === null ? '전체' : INTERVAL_NAMES[iv]}
            </button>
          ))}
        </div>
      </div>
      {analyses.error ? (
        <ErrorState error={analyses.error} onRetry={analyses.reload} />
      ) : !analyses.data ? (
        <SkeletonCard height={120} />
      ) : analyses.data.items.length === 0 ? (
        <div style={noteStyle}>아직 분석 기록이 없습니다. 시뮬레이터를 켜면 켠 시각 이후에 마감되는 봉부터 분석합니다.</div>
      ) : (
        <AnalysisTable rows={analyses.data.items} />
      )}
    </Card>
  )
}

function AnalysisTable({ rows }: { rows: AutosimAnalysisRow[] }) {
  return (
    <div className="table-scroll">
      <table style={{ ...TABLE, minWidth: 640 }}>
        <thead>
          <tr style={HEAD_ROW}>
            <th style={{ ...thStyle, ...left }}>봉 시작 (UTC)</th>
            <th style={{ ...thStyle, ...left }}>종목</th>
            <th style={{ ...thStyle, ...left }}>봉</th>
            <th style={thStyle}>총점</th>
            <th style={{ ...thStyle, ...left }}>판정</th>
            <th style={{ ...thStyle, ...left }}>결과</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(a => {
            const outcome = analysisOutcome(a)
            return (
              <tr key={a.id} style={BODY_ROW}>
                <td style={{ ...tdStyle, ...left, whiteSpace: 'nowrap' }}>{fmtTs(a.bar_open_time)}</td>
                <td style={{ ...tdStyle, ...left, color: 'var(--text)', fontWeight: 600 }}>{a.symbol}</td>
                <td style={{ ...tdStyle, ...left }}>{INTERVAL_NAMES[a.interval] ?? a.interval}</td>
                <td style={tdStyle}>{fmtScore(a.total)}</td>
                <td style={{ ...tdStyle, ...left }}>{a.side ? SIDE_LABELS[a.side] ?? a.side : '—'}</td>
                <td style={{ ...tdStyle, ...left, color: outcome.tone === 'trade' ? 'var(--text)' : MUTED, fontWeight: outcome.tone === 'trade' ? 600 : 400 }}>
                  {outcome.text}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
