import { CheckBoxItem, Input } from './ui'

export function ParamsForm({ values, onChange }: { values: Record<string, unknown>; onChange: (next: Record<string, unknown>) => void }) {
  return (
    <>
      {Object.entries(values).map(([key, value]) => typeof value === 'boolean' ? (
        <CheckBoxItem key={key} label={key} checked={value} onChange={(on) => onChange({ ...values, [key]: on })} />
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
