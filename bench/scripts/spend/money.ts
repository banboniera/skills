// USD is serialized as decimal text. Never round a cap, reservation or sum
// through binary floating point, even when the catalog uses scientific notation.
const zeroUnits = 0n
const radix = 10n
const decimalLimit = 4096
export class Money {
	public static readonly zero = new Money(zeroUnits, 0)
	private readonly units: bigint
	private readonly scale: number
	private constructor(units: bigint, scale: number) {
		this.units = units
		this.scale = scale
	}
	public static parse(value: unknown): Money {
		const text =
			typeof value === "number" || typeof value === "string"
				? String(value)
				: ""
		const match =
			text.length <= decimalLimit
				? /^\+?(?<whole>\d*)(?:\.(?<fraction>\d*))?(?:[eE](?<exponent>[+-]?\d+))?$/u.exec(
						text,
					)?.groups
				: undefined
		const whole = match?.whole ?? ""
		const fraction = match?.fraction ?? ""
		const exponent = Number(match?.exponent ?? 0)
		if ((!whole && !fraction) || Math.abs(exponent) > decimalLimit) {
			throw new Error("money must be finite and nonnegative")
		}
		const units = BigInt(whole + fraction)
		return units === zeroUnits
			? Money.zero
			: new Money(units, fraction.length - exponent)
	}

	public add(other: Money): Money {
		const scale = Math.max(this.scale, other.scale)
		return new Money(this.at(scale) + other.at(scale), scale)
	}

	public sub(other: Money): Money {
		const scale = Math.max(this.scale, other.scale)
		return new Money(this.at(scale) - other.at(scale), scale)
	}

	public compare(other: Money): number {
		const scale = Math.max(this.scale, other.scale)
		const a = this.at(scale),
			b = other.at(scale)
		return a < b ? -1 : Number(a > b)
	}

	public mul(other: Money): Money {
		return new Money(this.units * other.units, this.scale + other.scale)
	}

	public floorDiv(other: Money): bigint {
		const scale = Math.max(this.scale, other.scale)
		return this.at(scale) / other.at(scale)
	}

	public shift(exponent: number): Money {
		return new Money(this.units, this.scale - exponent)
	}

	public toString(): string {
		if (this.units === zeroUnits) return "0"
		if (this.scale <= 0) {
			return this.units.toString() + "0".repeat(Math.abs(this.scale))
		}
		const negative = this.units < zeroUnits
		const digits = (negative ? -this.units : this.units)
			.toString()
			.padStart(this.scale + 1, "0")
		const fraction = digits.slice(-this.scale).replace(/0+$/u, "")
		return (
			(negative ? "-" : "") +
			digits.slice(0, -this.scale) +
			(fraction ? `.${fraction}` : "")
		)
	}
	private at(scale: number): bigint {
		return this.scale === scale
			? this.units
			: this.units * radix ** BigInt(scale - this.scale)
	}
}
