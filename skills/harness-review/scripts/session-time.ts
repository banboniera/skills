const secondsPerHour = 3600
const secondsPerMinute = 60
const microsPerSecond = 1_000_000
const microsPerSecondBig = BigInt(microsPerSecond)
export const microsPerMillisecond = 1000n
const fractionDigits = 6
const weekLength = 7
const thursday = 3
const dayMillis = 86_400_000
const isoSecondsLength = 19
const firstYear = -62_135_596_800_000_000n
const afterLastYear = 253_402_300_800_000_000n

// Keep microseconds, including at the window edges and in fork entry identities.
const iso =
	/^(?<year>\d{4})(?<separator>-?)(?:(?<month>\d{2})\k<separator>(?<day>\d{2})|W(?<week>\d{2})(?:\k<separator>(?<weekday>[1-7]))?)(?:.(?<time>[\d:.,]+)(?:Z|(?<sign>[+-])(?<zone>[\d:.,]+))?)?$/su

const clockMicros = (time: string): bigint | undefined => {
	const match =
		/^(?<hour>[01]\d|2[0-3])(?:(?<separator>:?)(?<minute>[0-5]\d)(?:\k<separator>(?<second>[0-5]\d))?)?(?:[.,](?<fraction>\d+))?$/u.exec(
			time,
		)?.groups
	if (!match) return undefined
	const { hour, minute = "0", second = "0", fraction = "" } = match
	const seconds =
		Number(hour) * secondsPerHour +
		Number(minute) * secondsPerMinute +
		Number(second)
	return BigInt(
		seconds * microsPerSecond +
			Number(fraction.slice(0, fractionDigits).padEnd(fractionDigits, "0")),
	)
}

const weekStart = (
	year: string,
	week: string,
	weekday: string,
): number | undefined => {
	// Week one contains January 4. Each week's Thursday must fall in its ISO year.
	const fourth = new Date(`${year}-01-04T00:00:00Z`)
	const monday =
		fourth.getTime() +
		(weekLength * (Number(week) - 1) -
			((fourth.getUTCDay() + weekLength - 1) % weekLength)) *
			dayMillis
	if (
		new Date(monday + thursday * dayMillis).getUTCFullYear() !== Number(year)
	) {
		return undefined
	}
	return monday + (Number(weekday) - 1) * dayMillis
}
const calendarStart = (
	year: string,
	month: string,
	day: string,
): number | undefined => {
	const date = `${year}-${month}-${day}`
	const parsed = new Date(`${date}T00:00:00Z`)
	const midnight = parsed.getTime()
	if (!Number.isFinite(midnight) || !parsed.toISOString().startsWith(date)) {
		return undefined
	}
	return midnight
}

const zeroMicros = 0n

export const timestamp = (value: unknown): bigint | undefined => {
	if (typeof value !== "string") return undefined
	const parts = iso.exec(value)?.groups
	if (!parts) return undefined
	const {
		year = "",
		month = "",
		day = "",
		week,
		weekday = "1",
		time,
		sign,
		zone,
	} = parts
	if (year === "0000") return undefined
	const midnight = week
		? weekStart(year, week, weekday)
		: calendarStart(year, month, day)
	const clock = time ? clockMicros(time) : zeroMicros
	const offset = zone ? clockMicros(zone) : zeroMicros
	if (midnight === undefined || clock === undefined || offset === undefined) {
		return undefined
	}
	const result =
		BigInt(midnight) * microsPerMillisecond +
		clock +
		(sign === "-" ? offset : -offset)
	return result >= firstYear && result < afterLastYear ? result : undefined
}

export const formatTime = (value: bigint): string => {
	const fraction =
		((value % microsPerSecondBig) + microsPerSecondBig) % microsPerSecondBig
	const date = new Date(Number((value - fraction) / microsPerMillisecond))
		.toISOString()
		.slice(0, isoSecondsLength)
	return `${date + (fraction ? `.${String(fraction).padStart(fractionDigits, "0")}` : "")}+00:00`
}
