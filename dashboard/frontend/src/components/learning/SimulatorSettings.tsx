import { useState } from 'react'
import { getSettings, putSettings } from '../../lib/learningApi.ts'
import type { AutosimSettings } from '../../lib/learningApi.ts'
import { Card } from '../shared/Card'
import ErrorState from '../shared/ErrorState'
import { SkeletonCard } from '../shared/Skeleton'
import { MUTED, buttonStyle, errorStyle, errorText, inputStyle, noteStyle, titleStyle, useLoader } from './learningShared.ts'

// 설정 — 진입 금액 방식과 값. 바꾼 값은 그 뒤 새로 여는 포지션부터 적용된다
export function SimulatorSettings({ onSaved }: { onSaved: () => void }) {
  const settings = useLoader(getSettings)
  if (settings.error) return <ErrorState error={settings.error} onRetry={settings.reload} />
  if (!settings.data) return <SkeletonCard height={200} />
  return <SettingsForm initial={settings.data.autosim} onSaved={() => { settings.reload(); onSaved() }} />
}

function SettingsForm({ initial, onSaved }: { initial: AutosimSettings; onSaved: () => void }) {
  const [mode, setMode] = useState(initial.sizing_mode)
  const [riskPct, setRiskPct] = useState(String(initial.risk_pct))
  const [maxLeverage, setMaxLeverage] = useState(String(initial.max_leverage))
  const [leverage, setLeverage] = useState(String(initial.leverage))
  const [marginPct, setMarginPct] = useState(String(initial.margin_pct))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  const save = async () => {
    setBusy(true)
    setError(null)
    setSaved(false)
    try {
      await putSettings({
        autosim: {
          sizing_mode: mode, risk_pct: Number(riskPct), max_leverage: Number(maxLeverage),
          leverage: Number(leverage), margin_pct: Number(marginPct),
        },
      })
      setSaved(true)
      onSaved()
    } catch (e) {
      setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  const field = (label: string, hint: string, value: string, set: (v: string) => void) => (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.8rem', color: MUTED, maxWidth: 360 }}>
      {label}
      <input style={{ ...inputStyle, width: 140 }} inputMode="decimal" value={value} onChange={e => { set(e.target.value); setSaved(false) }} />
      <span style={{ ...noteStyle, fontSize: '0.74rem' }}>{hint}</span>
    </label>
  )

  return (
    <Card>
      <h3 style={titleStyle}>진입 금액 설정</h3>
      <div style={{ ...noteStyle, marginBottom: 12 }}>시작 금액은 가상 10,000 USDT이고 실제 돈은 쓰지 않습니다. 바꾼 값은 그 뒤에 새로 여는 포지션부터 적용됩니다.</div>
      <div role="radiogroup" aria-label="진입 금액 방식" style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 14 }}>
        {([
          ['risk_fixed', '손실 한도 고정 (권장)', '거래 한 건에서 잃기로 정한 금액(1R)이 자본의 일정 비율이 되게 수량을 정합니다. 손절이 강제 청산보다 먼저 오도록 레버리지도 알아서 고릅니다.'],
          ['fixed_multiple', '고정 배수', '자본의 일정 비율을 증거금으로 쓰고 레버리지를 고정합니다. 손절보다 먼저 강제 청산될 수 있습니다.'],
        ] as const).map(([value, title, desc]) => (
          <label key={value} style={{ display: 'flex', gap: 8, alignItems: 'flex-start', fontSize: '0.82rem', color: 'var(--text)', cursor: 'pointer' }}>
            <input type="radio" name="sizing_mode" checked={mode === value} onChange={() => { setMode(value); setSaved(false) }} style={{ marginTop: 3 }} />
            <span><b>{title}</b><br /><span style={{ color: MUTED, fontSize: '0.76rem' }}>{desc}</span></span>
          </label>
        ))}
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 20, marginBottom: 14 }}>
        {mode === 'risk_fixed' ? (
          <>
            {field('한 건에서 잃기로 정한 비율 (%)', '0.1~5. 예: 1이면 손절 시 자본의 약 1%를 잃습니다(수수료·펀딩비 별도).', riskPct, setRiskPct)}
            {field('최대 레버리지 (배)', '1~20. 이 안에서 손절이 먼저 오는 가장 높은 배수를 씁니다.', maxLeverage, setMaxLeverage)}
          </>
        ) : (
          <>
            {field('레버리지 (배)', '1~20.', leverage, setLeverage)}
            {field('한 건에 쓰는 증거금 비율 (%)', '1~50. 자본에서 이 비율을 증거금으로 씁니다.', marginPct, setMarginPct)}
          </>
        )}
      </div>
      <button style={buttonStyle(!busy)} disabled={busy} onClick={save}>{busy ? '저장하는 중...' : '저장'}</button>
      {saved && <span style={{ color: 'var(--ok)', fontSize: '0.8rem', marginLeft: 10 }}>저장했습니다. 새 포지션부터 적용됩니다.</span>}
      {error && <div style={{ ...errorStyle, marginTop: 10 }}>{error}</div>}
    </Card>
  )
}
