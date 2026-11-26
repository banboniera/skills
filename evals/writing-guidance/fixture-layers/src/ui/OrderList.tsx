import type { Order } from '../db/orders'
import { listOrders } from '../api/orders'

export async function OrderList(): Promise<string> {
  const orders: Order[] = await listOrders()
  return orders.map((o) => o.id).join(', ')
}
