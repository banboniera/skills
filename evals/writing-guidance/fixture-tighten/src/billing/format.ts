import type { Cents } from './money'

export const formatCents = (amount: Cents): string => `$${Math.trunc(amount / 100)}.${String(Math.abs(amount % 100)).padStart(2, '0')}`
