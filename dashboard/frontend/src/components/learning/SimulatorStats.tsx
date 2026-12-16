import { useCallback } from 'react'
import { getAutosimStats } from '../../lib/learningApi.ts'
import type { AutosimStatsTable, Ruleset } from '../../lib/learningApi.ts'
import { Card } from '../shared/Card'
import ErrorState from '../shared/ErrorState'
import { SkeletonCard } from '../shared/Skeleton'
import { DIM, MUTED, noteStyle, pnlColor, tdStyle, thStyle, titleStyle, useLoader } from './learningShared.ts'
import { baselineRows, fmtR, fmtRate, isEmptyStats, sampleNote, statsSections } from './simulatorView.ts'
import type { StatsRow } from './simulatorView.ts'

// 자동 실행의 통계 — 규칙별로 닫힌 거래만 센다
export function SimulatorStats({ ruleset }: { ruleset: Ruleset }) {
  const load = useCallback(() => getAutosimStats(ruleset), [ruleset])
  const res = useLoader(load)
  if (res.error) return <ErrorState error={res.error} onRetry={res.reload} />
  if (!res.data) return <SkeletonCard height={240} />
  const stats = res.data.stats
  if (!stats || isEmptyStats(stats)) {
    return (
      <Card>
        <h3 style={titleStyle}>통계 (규칙 {ruleset})</h3>
        <div style={noteStyle}>아직 닫힌 거래가 없어 통계를 낼 수 없습니다. 거래가 닫힐 때마다 여기에 쌓입니다.</div>
        <StatsGuide />
      </Card>
    )
  }
  return (
    <Card>
      <h3 style={titleStyle}>통계 (규칙 {ruleset}, 닫힌 거래만)</h3>
      <StatsTables stats={stats} />
      <StatsGuide />
    </Card>
  )
}

// 통계 표 묶음 — 자동 실행과 과거 검증 결과가 함께 쓴다
export function StatsTables({ stats }: { stats: AutosimStatsTable }) {
  const baselines = baselineRows(stats)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      {statsSections(stats).map(section => (
        <StatsTable key={section.title} title={section.title} rows={section.rows} withBaseline={baselines.length > 0} />
      ))}
      {baselines.length > 0 && (
        <div>
          <StatsTable title="기준선 (비교용: 신호 없이 같은 계획을 실행한 결과)" rows={baselines} withBaseline={false} />
          <div style={{ ...noteStyle, marginTop: 6 }}>
            신호의 성적은 같은 방향 기준선과의 차이로 봅니다. 위 표의 「기준선 대비」는 이 칸의 거래와 같은 봉·방향 구성의 기준선 평균 R을 뺀 값입니다.
          </div>
        </div>
      )}
    </div>
  )
}

function StatsTable({ title, rows, withBaseline }: { title: string; rows: StatsRow[]; withBaseline: boolean }) {
  return (
    <div>
      <div style={{ color: DIM, fontSize: '0.78rem', marginBottom: 4 }}>{title}</div>
      <div className="table-scroll">
        <table style={{ width: '100%', minWidth: withBaseline ? 660 : 560, borderCollapse: 'collapse', fontSize: '0.78rem' }}>
          <thead>
            <tr style={{ color: DIM, textAlign: 'right', borderBottom: '1px solid var(--line)', whiteSpace: 'nowrap' }}>
              <th style={{ ...thStyle, textAlign: 'left' }}>구분</th>
              <th style={thStyle}>거래 수</th>
              <th style={thStyle}>평균 R (비용 후)</th>
              <th style={thStyle}>중앙값 R</th>
              <th style={thStyle}>승률*</th>
              <th style={thStyle}>평균 R (비용 전)</th>
              {withBaseline && <th style={thStyle}>기준선 대비</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ label, cell }) => {
              const note = sampleNote(cell)
              return (
                <tr key={label} style={{ textAlign: 'right', borderBottom: '1px solid var(--line)' }}>
                  <td style={{ ...tdStyle, textAlign: 'left', color: 'var(--text)' }}>
                    {label}
                    {note && <span style={{ color: 'var(--warn-text)', marginLeft: 6, fontSize: '0.72rem' }}>{note}</span>}
                  </td>
                  <td style={tdStyle}>{cell.n}</td>
                  <td style={{ ...tdStyle, color: pnlColor(cell.avg_r), fontWeight: 700 }}>{fmtR(cell.avg_r)}</td>
                  <td style={{ ...tdStyle, color: pnlColor(cell.median_r) }}>{fmtR(cell.median_r)}</td>
                  <td style={tdStyle}>{fmtRate(cell.win_rate)}</td>
                  <td style={{ ...tdStyle, color: pnlColor(cell.avg_r_gross) }}>{fmtR(cell.avg_r_gross)}</td>
                  {withBaseline && <td style={{ ...tdStyle, color: pnlColor(cell.diff_vs_baseline) }}>{fmtR(cell.diff_vs_baseline)}</td>}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// 표를 읽는 법 — R과 승률의 뜻
function StatsGuide() {
  return (
    <div style={{ ...noteStyle, marginTop: 14, color: MUTED, lineHeight: 1.6 }}>
      <div><b>R</b>: 1R은 거래 한 건에서 잃기로 정한 금액(진입가에서 손절가까지의 거리)입니다. 평균 R이 0보다 커야 비용을 내고도 남는 장사입니다.</div>
      <div><b>평균 R (비용 후)</b>: 수수료와 펀딩비를 모두 뺀 값입니다. 가장 먼저 볼 숫자입니다.</div>
      <div><b>*승률</b>: 본전에서 끝난 거래(일부 익절 후 본전)까지 이긴 것으로 세므로 높게 나오기 쉽습니다. 평균 R과 함께 보세요.</div>
      <div><b>표본 부족</b>: 거래가 30건보다 적은 칸은 우연일 수 있어 참고만 하세요.</div>
    </div>
  )
}
