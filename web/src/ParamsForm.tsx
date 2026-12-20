import { CheckBoxItem, Dropdown, Input } from './ui'
import { isTimeframeCode, isTimeframeParam, TIMEFRAME_CODES } from './timeframes'

const TIMEFRAME_OPTIONS = TIMEFRAME_CODES.map((tf) => ({ value: tf, label: tf }))

export function ParamsForm({ values, onChange }: { values: Record<string, unknown>; onChange: (next: Record<string, unknown>) => void }) {
  return (
    <>
      {Object.entries(values).map(([key, value]) => typeof value === 'boolean' ? (
        <CheckBoxItem key={key} label={key} checked={value} onChange={(on) => onChange({ ...values, [key]: on })} />
      ) : isTimeframeParam(key, value) ? (
        <span key={key} className="param-row">{key}
          <Dropdown
            label={key}
            value={isTimeframeCode(value) ? value : ''}
            placeholder={String(value) || 'Pilih timeframe'}
            options={TIMEFRAME_OPTIONS}
            onChange={(next) => onChange({ ...values, [key]: next })}
          />
        </span>
      ) : (
        <label key={key}>{key}
          {typeof value === 'number' ? (
            <Input type="number" step="any" size="small" defaultValue={value} onChange={(e) => e.target.value !== '' && onChange({ ...values, [key]: Number(e.target.value) })} />
          ) : (
            <Input size="small" value={String(value)} onChange={(e) => onChange({ ...values, [key]: e.target.value })} />
          )}
        </label>
      ))}
    </>
  )
}
