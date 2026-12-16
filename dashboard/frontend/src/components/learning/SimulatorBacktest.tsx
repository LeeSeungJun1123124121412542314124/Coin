import { useCallback, useEffect, useRef, useState } from 'react'
import {
  getAutosimBacktest, getAutosimBacktests, getSymbols, startAutosimBacktest,
} from '../../lib/learningApi.ts'
import type { AutosimInterval, Ruleset } from '../../lib/learningApi.ts'
import { Card } from '../shared/Card'
import ErrorState from '../shared/ErrorState'
import { SkeletonCard } from '../shared/Skeleton'
import { StatsTables } from './SimulatorStats.tsx'
import {
  DIM, MUTED, buttonStyle, errorStyle, errorText, inputStyle, noteStyle, toggleStyle, titleStyle, useLoader,
} from './learningShared.ts'
import {
  BACKTEST_DAY_CHOICES, RULESETS, RULESET_LABELS, backtestStatusLabel, fmtR, isBacktestRunning, isEmptyStats,
  progressPercent,
} from './simulatorView.ts'

const POLL_MS = 2000
const INTERVAL_CHOICES: [AutosimInterval, string][] = [['1d', '일봉'], ['4h', '4시간봉'], ['1h', '1시간봉']]

// 과거 검증 — 같은 규칙을 과거 봉에 돌려 보는 백그라운드 작업. 시작하면 진행 상태를 2초마다 읽는다
export function SimulatorBacktest({ ruleset }: { ruleset: Ruleset }) {
  const [openId, setOpenId] = useState<number | null>(null)
  const list = useLoader(getAutosimBacktests)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <StartForm
        ruleset={ruleset}
        onStarted={id => { setOpenId(id); list.reload() }}
      />
      {openId !== null && <BacktestResult key={openId} id={openId} onChanged={list.reload} />}
      <Card>
        <h3 style={titleStyle}>지난 과거 검증</h3>
        {list.error ? (
          <ErrorState error={list.error} onRetry={list.reload} />
        ) : !list.data ? (
          <SkeletonCard height={80} />
        ) : list.data.items.length === 0 ? (
          <div style={noteStyle}>아직 실행한 과거 검증이 없습니다.</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {list.data.items.map(item => (
              <button
                key={item.run_id}
                onClick={() => setOpenId(item.run_id)}
                style={{
                  display: 'flex', flexWrap: 'wrap', gap: '4px 14px', alignItems: 'baseline', textAlign: 'left', cursor: 'pointer',
                  background: item.run_id === openId ? 'var(--bg-inset)' : 'transparent',
                  border: '1px solid var(--border)', borderRadius: 8, padding: '8px 12px', fontSize: '0.8rem', color: MUTED,
                }}
              >
                <b style={{ color: 'var(--text)' }}>#{item.run_id}</b>
                <span>{(item.symbols ?? []).join(', ')}</span>
                <span>{item.intervals.join('·')}</span>
                <span>규칙 {item.ruleset}</span>
                <span>{backtestStatusLabel(item.status)}</span>
                {item.overall && item.overall.n > 0 && <span>거래 {item.overall.n}건 · 평균 R {fmtR(item.overall.avg_r)}</span>}
              </button>
            ))}
          </div>
        )}
      </Card>
    </div>
  )
}

function StartForm({ ruleset, onStarted }: { ruleset: Ruleset; onStarted: (id: number) => void }) {
  const symbols = useLoader(getSymbols)
  const [picked, setPicked] = useState<string | null>(null)
  const [intervals, setIntervals] = useState<AutosimInterval[]>(['1d'])
  const [days, setDays] = useState<number | null>(90)
  const [rules, setRules] = useState<Ruleset>(ruleset)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const names = (symbols.data ?? []).map(s => s.symbol)
  const symbol = picked ?? names[0] ?? null
  const canStart = !busy && symbol !== null && intervals.length > 0

  const toggle = (iv: AutosimInterval) =>
    setIntervals(cur => (cur.includes(iv) ? cur.filter(x => x !== iv) : [...cur, iv]))

  const start = async () => {
    if (symbol === null) return
    setBusy(true)
    setError(null)
    try {
      const res = await startAutosimBacktest({ symbols: [symbol], intervals, days, ruleset: rules })
      onStarted(res.run_id)
    } catch (e) {
      setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <h3 style={titleStyle}>과거 검증 실행</h3>
      <div style={{ ...noteStyle, marginBottom: 12, lineHeight: 1.6 }}>
        자동 실행과 같은 규칙을 과거 봉에 처음부터 적용해 봅니다. 매 시점에는 그때까지 마감된 봉만 씁니다.
        기준선(점수와 무관하게 항상 롱 또는 항상 숏)도 함께 돌려 신호가 도움이 됐는지 비교합니다.
        한 번에 하나만 실행할 수 있고, 긴 기간은 오래 걸리니 처음에는 짧게 해 보세요.
      </div>
      {symbols.error ? (
        <ErrorState error={symbols.error} onRetry={symbols.reload} />
      ) : names.length === 0 ? (
        <div style={noteStyle}>{symbols.data ? '추적 종목이 없습니다. 위에서 종목을 먼저 추가하세요.' : '불러오는 중...'}</div>
      ) : (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 16, alignItems: 'flex-end' }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.78rem', color: MUTED }}>
            종목
            <select style={inputStyle} value={symbol ?? ''} onChange={e => setPicked(e.target.value)}>
              {names.map(s => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.78rem', color: MUTED }}>
            봉
            <div style={{ display: 'flex', gap: 6 }}>
              {INTERVAL_CHOICES.map(([iv, label]) => (
                <button key={iv} aria-pressed={intervals.includes(iv)} style={toggleStyle(intervals.includes(iv))} onClick={() => toggle(iv)}>
                  {label}
                </button>
              ))}
            </div>
          </div>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.78rem', color: MUTED }}>
            기간
            <select style={inputStyle} value={String(days)} onChange={e => setDays(e.target.value === 'null' ? null : Number(e.target.value))}>
              {BACKTEST_DAY_CHOICES.map(c => <option key={String(c.days)} value={String(c.days)}>{c.label}</option>)}
            </select>
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.78rem', color: MUTED }}>
            규칙
            <select style={inputStyle} value={rules} onChange={e => setRules(e.target.value as Ruleset)}>
              {RULESETS.map(r => <option key={r} value={r}>{RULESET_LABELS[r]}</option>)}
            </select>
          </label>
          <button style={buttonStyle(canStart)} disabled={!canStart} onClick={start}>{busy ? '시작하는 중...' : '과거 검증 시작'}</button>
        </div>
      )}
      {error && <div style={{ ...errorStyle, marginTop: 10 }}>{error}</div>}
    </Card>
  )
}

function BacktestResult({ id, onChanged }: { id: number; onChanged: () => void }) {
  const load = useCallback(() => getAutosimBacktest(id), [id])
  const res = useLoader(load)
  const { data, reload } = res
  const running = isBacktestRunning(data)

  // 진행 중이면 2초 뒤 다시 읽고, 끝나면 목록도 새로 읽는다
  useEffect(() => {
    if (!running) return
    const t = setTimeout(reload, POLL_MS)
    return () => clearTimeout(t)
  }, [running, data, reload])
  const wasRunning = useRef(false)
  useEffect(() => {
    if (running) {
      wasRunning.current = true
    } else if (wasRunning.current) {
      wasRunning.current = false
      onChanged()
    }
  }, [running, onChanged])

  if (res.error) return <Card><ErrorState error={res.error} onRetry={res.reload} /></Card>
  if (!data) return <SkeletonCard height={160} />
  const percent = progressPercent(data.progress)
  const stats = data.summary?.stats
  const failure = data.progress?.error ?? data.summary?.error

  return (
    <Card>
      <h3 style={{ ...titleStyle, marginBottom: 6 }}>
        과거 검증 #{id} · {(data.params?.symbols ?? []).join(', ')} · 규칙 {data.params?.ruleset ?? '1.0'}
        <span style={{ color: MUTED, fontWeight: 500, marginLeft: 10 }}>{backtestStatusLabel(data.status)}</span>
      </h3>
      {running && (
        <div style={{ margin: '8px 0 12px' }}>
          <div style={{ height: 8, background: 'var(--bg-inset)', borderRadius: 999, overflow: 'hidden' }}>
            <div style={{ width: `${percent ?? 5}%`, height: '100%', background: 'var(--accent)' }} />
          </div>
          <div style={{ ...noteStyle, marginTop: 4 }}>
            {percent === null ? '봉을 읽는 중...' : `계산 중 ${percent}% (${data.progress?.done}/${data.progress?.total}시간 단계)`}
          </div>
        </div>
      )}
      {data.status === 'interrupted' && (
        <div style={{ ...errorStyle, marginBottom: 8 }}>서버가 다시 시작되어 이 과거 검증은 중단됐습니다. 결과는 없습니다. 다시 실행하세요.</div>
      )}
      {data.status === 'failed' && <div style={{ ...errorStyle, marginBottom: 8 }}>실패했습니다: {failure ?? '원인을 알 수 없음'}</div>}
      {data.status === 'done' && stats && (
        isEmptyStats(stats) ? (
          <div style={noteStyle}>이 구간에서는 모의 진입한 거래가 없습니다. 기간을 늘리거나 다른 봉으로 다시 해 보세요.</div>
        ) : (
          <>
            {data.summary?.elapsed_s !== undefined && <div style={{ ...noteStyle, marginBottom: 10 }}>계산 {data.summary.elapsed_s}초</div>}
            <StatsTables stats={stats} />
            <div style={{ ...noteStyle, marginTop: 12, color: DIM }}>
              과거 검증은 이미 알려진 구간에서 규칙을 돌린 결과라, 좋게 나와도 앞으로의 성적을 보장하지 않습니다.
            </div>
          </>
        )
      )}
    </Card>
  )
}
