export type Cents = number & { readonly __brand: 'Cents' }

export function roundHalfEven(value: number): Cents {
  const floor = Math.floor(value)
  const diff = value - floor
  if (diff > 0.5) return (floor + 1) as Cents
  if (diff < 0.5) return floor as Cents
  return (floor % 2 === 0 ? floor : floor + 1) as Cents
}
