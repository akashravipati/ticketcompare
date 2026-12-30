import { describe, expect, it } from 'vitest'
import { feeStatusLabel, formatMoney, marketplaceStatusLabel, safeExternalHref } from './format'

describe('format helpers', () => {
  it('formats integer cents safely and handles null', () => {
    expect(formatMoney(6100, false)).toBe('$61')
    expect(formatMoney(4388, true)).toBe('$43.88')
    expect(formatMoney(null)).toBe('—')
    expect(formatMoney(undefined)).toBe('—')
  })

  it('labels fee and marketplace statuses honestly', () => {
    expect(feeStatusLabel('all_in_taxes_unknown').tone).toBe('emerald')
    expect(feeStatusLabel('base_before_fees').tone).toBe('amber')
    expect(feeStatusLabel('fee_status_unknown').label).toBe('Fees unverified')
    expect(marketplaceStatusLabel('credentials_required').label).toBe('API key required')
    expect(marketplaceStatusLabel('partner_approval_required').label).toBe('Partner approval')
  })

  it('validates external URLs to https only', () => {
    expect(safeExternalHref('https://www.tickpick.com/buy/1')).toBe('https://www.tickpick.com/buy/1')
    expect(safeExternalHref('javascript:alert(1)')).toBeNull()
    expect(safeExternalHref('http://www.tickpick.com')).toBeNull()
    expect(safeExternalHref(null)).toBeNull()
  })
})
