import { selectOrders, type Order } from '../db/orders'

export const listOrders = (): Promise<Order[]> => selectOrders()
