export type Order = { id: string; totalCents: number }

export async function selectOrders(): Promise<Order[]> {
  return []
}

export async function insertOrder(order: Order): Promise<void> {
  void order
}
