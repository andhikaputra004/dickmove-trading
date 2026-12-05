export function ParamsForm({ values, onChange }: { values: Record<string, unknown>; onChange: (next: Record<string, unknown>) => void }) {
  return (
    <>
      {Object.entries(values).map(([key, value]) => (
        <label key={key}>{key}
          {typeof value === 'boolean' ? (
            <input type="checkbox" checked={value} onChange={(e) => onChange({ ...values, [key]: e.target.checked })} />
          ) : typeof value === 'number' ? (
            <input type="number" step="any" defaultValue={value} onChange={(e) => e.target.value !== '' && onChange({ ...values, [key]: Number(e.target.value) })} />
          ) : (
            <input value={String(value)} onChange={(e) => onChange({ ...values, [key]: e.target.value })} />
          )}
        </label>
      ))}
    </>
  )
}
