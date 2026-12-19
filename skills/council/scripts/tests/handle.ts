export const timeout = (message = "still running"): Error =>
	Object.assign(new Error(message), { name: "TimeoutError" })

export class Handle {
	public id: string
	public result: unknown
	public cancelled = false
	public waits: number[] = []
	public constructor(member: string, result: unknown) {
		this.id = `${member}-job`
		this.result = result
	}
	public async status(): Promise<string> {
		return this.cancelled ? "cancelled" : "running"
	}
	public async wait(options: { timeout: number }): Promise<unknown> {
		this.waits.push(options.timeout)
		if (this.result === null) {
			throw this.cancelled ? new Error("cancelled") : timeout()
		}
		if (Error.isError(this.result)) throw this.result
		return this.result
	}
	public async cancel(): Promise<boolean> {
		this.cancelled = true
		return true
	}
}
