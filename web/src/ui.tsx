/** The one place the app imports OpenUI from, plus the small wrappers that keep call sites short. */
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@openuidev/react-ui'

export {
  Button, Callout, Card, CheckBoxItem, IconButton, Input,
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow, ScrollableTable,
  TooltipWrapper, ThemeProvider,
} from '@openuidev/react-ui'

export { Modal } from '@openuidev/react-ui/Modal'

export interface DropdownOption { value: string; label: string }

/**
 * A select with a native-select-like API: the accessible name is `label`, the options are plain data.
 * Radix forbids an item with an empty value; an empty `value` clears the selection and shows `placeholder`.
 */
export function Dropdown({ label, value, options, onChange, placeholder, disabled, onOpen, size = 'sm' }: {
  label: string
  value: string
  options: DropdownOption[]
  onChange: (value: string) => void
  placeholder?: string
  disabled?: boolean
  onOpen?: () => void
  size?: 'sm' | 'md' | 'lg'
}) {
  return (
    <Select value={value} onValueChange={onChange} onOpenChange={(open) => open && onOpen?.()} disabled={disabled} size={size}>
      <SelectTrigger aria-label={label} size={size}><SelectValue placeholder={placeholder ?? label} /></SelectTrigger>
      <SelectContent>{options.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}</SelectContent>
    </Select>
  )
}
