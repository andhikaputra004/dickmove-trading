import type { Page } from '@playwright/test'

/** Open the OpenUI select with accessible name `label` and pick the option with text `option`. */
export async function chooseOption(page: Page, label: string, option: string) {
  await page.getByRole('combobox', { name: label, exact: true }).click()
  await page.getByRole('option', { name: option, exact: true }).click()
}

/** The text a select currently shows. */
export async function selectedOption(page: Page, label: string) {
  return (await page.getByRole('combobox', { name: label, exact: true }).textContent())?.trim() ?? ''
}
