import { selectOrders } from '../db/orders'

export async function nightlyReport(): Promise<number> {
  return (await selectOrders()).length
}
