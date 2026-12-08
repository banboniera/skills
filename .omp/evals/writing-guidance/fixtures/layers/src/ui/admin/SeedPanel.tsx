import { insertOrder } from '../../db/orders'

export async function seed(): Promise<void> {
  await insertOrder({ id: 'demo-1', totalCents: 1200 })
}
