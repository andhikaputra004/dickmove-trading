export const formatTime = (ms: number) => new Date(ms).toISOString().slice(0, 16).replace('T', ' ')
export const formatNumber = (value: number | null, digits = 2) =>
  value === null ? '–' : value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
/** value of <input type="datetime-local">, read as UTC */
export const parseUtc = (text: string) => (text ? Date.parse(`${text}Z`) : null)
/** a price without float noise, at most 5 decimals */
export const formatPrice = (value: number | null | undefined) => (value == null ? '–' : String(Number(value.toFixed(5))))
