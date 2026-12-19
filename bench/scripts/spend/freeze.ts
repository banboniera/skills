import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { fingerprint } from "../core.ts"

import type { JsonObject } from "../core.ts"

export class Freeze {
	public readonly id: string
	public readonly digest: string
	public readonly experiment: JsonObject
	public readonly holdout: string | null
	public constructor(
		id: string,
		digest: string,
		experiment: JsonObject,
		holdout: string | null = null,
	) {
		this.id = id
		this.digest = digest
		this.experiment = experiment
		this.holdout = holdout
	}
	public static fromFields(
		id: string,
		digest: string,
		fields: string,
		holdout: string | null = null,
	): Freeze {
		const experiment: unknown = JSON.parse(fields)
		if (!isRecord(experiment)) throw new Error("Invalid frozen experiment")
		return new Freeze(id, digest, experiment, holdout)
	}
	public checkDesign(design: JsonObject): void {
		if (fingerprint(this.experiment.design) !== fingerprint(design)) {
			throw new Error("confirmation suite does not match the frozen design")
		}
	}
}
