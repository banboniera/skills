export const microsPerMillisecond = 1000n
const microsPerSecond = 1_000_000n
const dayDigits = 2
const fractionDigits = 6
const isoSecondsLength = 19
const firstYear = -62_135_596_800_000_000n
const afterLastYear = 253_402_300_800_000_000n

// Parse whole seconds separately so Date doesn't round away microseconds.
const iso =
	/^(?<date>\d{4}-\d{2}-\d{2})(?:T(?<clock>(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(?<fraction>\d+))?(?<zone>Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?)?$/u

export const timestamp = (value: unknown): bigint | undefined => {
	if (typeof value !== "string") return undefined
	const parts = iso.exec(value)?.groups
	if (!parts?.date || parts.date.startsWith("0000")) return undefined
	const { date, clock = "00:00:00", fraction = "", zone = "Z" } = parts
	// Reject normalized dates such as February 31 before applying the offset.
	const local = new Date(`${date}T${clock}Z`)
	if (local.getUTCDate() !== Number(date.slice(-dayDigits))) return undefined
	const millis =
		zone === "Z" ? local.getTime() : Date.parse(`${date}T${clock}${zone}`)
	const micros = BigInt(
		fraction.slice(0, fractionDigits).padEnd(fractionDigits, "0"),
	)
	const result = BigInt(millis) * microsPerMillisecond + micros
	return result >= firstYear && result < afterLastYear ? result : undefined
}

export const formatTime = (value: bigint): string => {
	const fraction =
		((value % microsPerSecond) + microsPerSecond) % microsPerSecond
	const date = new Date(Number((value - fraction) / microsPerMillisecond))
		.toISOString()
		.slice(0, isoSecondsLength)
	return `${date + (fraction ? `.${String(fraction).padStart(fractionDigits, "0")}` : "")}+00:00`
}
