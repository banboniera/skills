// Exercise the JS eval bridge contract without model calls.
import { expect, test } from "bun:test"

import { Council, MODELS } from "./council.ts"
import { Handle, timeout } from "./tests/handle.ts"

import type {
	Assertion,
	Batch,
	FINDING,
	Handle as BridgeHandle,
	Parsed,
	Proposal,
	QUESTION,
} from "./schema.ts"

const present = <T>(value: T | undefined | null): T => {
	if (value === undefined || value === null) throw new Error("Expected a value")
	return value
}
const MEMBERS = Object.keys(MODELS)
const OPUS = present(MEMBERS[0])
const SOL = present(MEMBERS[1])
const FABLE = present(MEMBERS[2])
const ASTRA = present(MEMBERS[3])
const BY_MODEL = Object.fromEntries(
	Object.entries(MODELS).map(([member, model]) => [model, member]),
)
const BRIEF = { decision: "Decide", requirements: ["Read only"], context: [] }
type Spawn = ConstructorParameters<typeof Council>[0]
type Wait = ConstructorParameters<typeof Council>[1]
type Questions = Parameters<Council["verify"]>[0]

const record = (
	observation = "Direct status: running",
	source = "record:1",
	version = "r1",
): Parameters<Council["observe"]>[0] => ({
	observation,
	source,
	origin: "worker registry",
	version,
	kind: "direct",
})

const proposal = (
	recommendation: string,
	claim = "Worker active",
): Omit<Proposal, "claims"> & { claims: [Assertion] } => ({
	recommendation,
	claims: [
		{
			claim,
			type: "fact",
			scope: "worker W",
			evidence: record(),
			impact: "Cannot release lease",
		},
	],
	caveats: ["Status could be stale; release on confirmed exit"],
	exposed: false,
})

const finding = (text: string): Parsed<typeof FINDING> => ({
	observations: [record(text)],
	limitations: [],
})

const check = (question = "State?"): Parsed<typeof QUESTION> => ({
	question,
	context: [],
	evidence: ["record:1"],
})

const barrier: Wait = async (
	handles,
	{ timeout: seconds, raiseErrors }: { timeout: number; raiseErrors: boolean },
) =>
	Promise.all(
		handles.map(async (handle) => {
			try {
				return await handle.wait({ timeout: seconds })
			} catch (error) {
				if (
					raiseErrors ||
					!Error.isError(error) ||
					error.name === "TimeoutError"
				) {
					throw error
				}
				return error
			}
		}),
	)

const snapshotWait: Wait = async (handles, options) => {
	// The host consumes all settled rows before JS decodes the first slot.
	const snapshots = handles.map((handle) => {
		if (!(handle instanceof Handle)) throw new TypeError("Expected test handle")
		const snapshot = new Handle(handle.id, handle.result)
		if (handle.result !== null) handle.result = new Error("expired")
		return snapshot
	})
	return barrier(snapshots, options)
}

class Panel {
	public members = new Map<string, Handle>()
	public prompts = new Map<string, string>()
	public dispatched: string[] = []
	public profiles = new Set<string>()
	public labels: Record<string, string | undefined> = {}
	public now = 0
	public wait = barrier
	public panel = new Council(
		(prompt, options) => this.spawn(prompt, options),
		async (handles, options) => this.wait(handles, options),
		() => this.now,
	)

	public spawn: Spawn = async (prompt, options) => {
		const member = present(BY_MODEL[options.model])
		this.labels[member] = options.label
		this.profiles.add(options.agent)
		this.dispatched.push(member)
		expect(options.schemaMode).toBe("strict")
		const handle = this.members.get(member)
		if (!handle) throw new Error("unavailable")
		this.prompts.set(member, prompt)
		if (typeof handle.result !== "string") return handle
		return new Handle(
			member,
			"properties" in options.schema
				? proposal(handle.result, `${member} claim`)
				: finding(handle.result),
		)
	}
	public add(member: string, result: unknown): Handle {
		const handle = new Handle(member, result)
		this.members.set(member, handle)
		return handle
	}
	public async discover(
		size: number | "full" = "full",
		fresh = size === "full",
	): Promise<Batch<string[]>> {
		return this.panel.discover(BRIEF, { fresh, size })
	}
	public async twoAnswers(): Promise<Record<string, string[]>> {
		this.add(OPUS, "one")
		this.add(SOL, "two")
		const [index] = await this.discover()
		return index
	}
	public verifierReply(result: unknown): void {
		for (const member of this.members.keys()) this.add(member, result)
	}
	public claimIds(text: string): string[] {
		return this.panel
			.unresolved()
			.filter((cid) => this.panel.claim(cid).claim === text)
	}
	public choices(): Record<string, string> {
		return Object.fromEntries(
			Object.entries(this.panel.options()).map(([label, option]) => [
				label,
				option.recommendation,
			]),
		)
	}
	public sortedChoices(): string[] {
		const choices = Object.values(this.panel.options()).map(
			(option) => option.recommendation,
		)
		choices.sort()
		return choices
	}
}

const failLabeledSpawns = (h: Panel, members: readonly string[]): void => {
	const { spawn } = h
	h.spawn = async (prompt, options): Promise<BridgeHandle> => {
		const member = present(BY_MODEL[options.model])
		if (members.includes(member) && options.label) {
			return h.add(member, new Error("quota exceeded"))
		}
		return spawn(prompt, options)
	}
}

test("full panel preserves every valid recommendation", async () => {
	const h = new Panel()
	for (const member of MEMBERS) h.add(member, member)
	const [, missing] = await h.discover()
	expect(missing).toStrictEqual({})
	expect(h.sortedChoices()).toStrictEqual(MEMBERS.toSorted())
	expect(Object.values(h.labels).every((label) => label === undefined)).toBe(
		true,
	)
})

test("malformed briefs, invalid sizes and repeated starts cannot dispatch", async () => {
	const h = new Panel()
	for (const size of [1, 2.5, MEMBERS.length + 1]) {
		await expect(h.discover(size)).rejects.toThrow(/at least two/u)
	}
	await expect(
		h.panel.discover({ ...BRIEF, context: ["  "] }, { size: 2, fresh: true }),
	).rejects.toThrow(/context/u)
	expect(h.dispatched).toStrictEqual([])
	await h.twoAnswers()
	await expect(h.discover()).rejects.toThrow(/new Council/u)
	expect(h.dispatched).toStrictEqual(MEMBERS)
})

test("exposed and malformed replies do not count or leak private fields", async () => {
	const h = new Panel()
	h.add(SOL, { ...proposal("prior"), exposed: true })
	h.add(OPUS, { recommendation: "missing evidence" })
	h.add(ASTRA, { ...proposal("idea"), tool_log: "private trace" })
	h.add(FABLE, { ...proposal("empty"), claims: [] })
	const [answers, missing] = await h.discover()
	expect(answers).toStrictEqual({})
	expect(missing[SOL]).toContain("exposed")
	for (const member of [OPUS, ASTRA, FABLE]) {
		expect(missing[member]).toContain("invalid reply")
	}
	expect(JSON.stringify(missing)).not.toContain("private trace")
})

test("non-boolean exposure does not count as unexposed", async () => {
	const h = new Panel()
	h.add(OPUS, { ...proposal("non-boolean"), exposed: 0 })
	const [answers, missing] = await h.discover()
	expect(answers).toStrictEqual({})
	expect(missing[OPUS]).toContain("invalid reply")
})

test("evidence stays available without flooding the index or revealing recommendations", async () => {
	const h = new Panel()
	h.add(SOL, "retain")
	h.add(OPUS, "replace")
	const [index] = await h.discover()
	expect(JSON.stringify(index)).not.toContain("Direct status")
	const claim = h.panel.claim(present(index.A?.[0]))
	for (const word of ["replace", "retain"]) {
		expect(JSON.stringify([index, claim])).not.toContain(word)
	}
	expect(present(claim.assertions[0]).impact).toBe("Cannot release lease")
	const eid = present(present(claim.assertions[0]).evidence)
	h.panel.evidence(eid).source = "changed"
	expect(h.panel.evidence(eid)).toStrictEqual(record())
	const votes = { ...check(), votes: 3 }
	await expect(
		h.panel.verify({ risk: [present(index.A), votes] }),
	).rejects.toThrow(/question/u)
})

test("frozen proposals stay intact across verification", async () => {
	const h = new Panel()
	for (const member of [OPUS, SOL]) {
		h.add(member, { ...proposal(member, member), caveats: ["deadline"] })
	}
	const [index] = await h.discover()
	const snapshot = h.panel.options()
	const option = present(snapshot.A)
	option.caveats.length = 0
	option.recommendation = "changed"
	h.verifierReply(finding("The deadline is Friday"))
	const [, gaps] = await h.panel.verify({
		risk: [present(index.A), check("What does the record establish?")],
	})
	expect(gaps).toStrictEqual({})
	expect(h.panel.options().A?.caveats).toStrictEqual(["deadline"])
	expect(h.sortedChoices()).toStrictEqual([OPUS, SOL])
})

test("briefs and blind checks send repeats once without dropping contrary records", async () => {
	const h = new Panel()
	h.add(OPUS, "hold")
	h.add(SOL, "release")
	const rule = "No writes"
	const first = "A@r1 running"
	const second = "A@r2 stopped"
	const third = "B@r1 running"
	const records = [first, second, third, first]
	const brief = {
		decision: "Release?",
		requirements: [rule, rule],
		context: [rule, ...records],
	}
	const [index] = await h.panel.discover(brief, { fresh: false, size: 2 })
	const payload = (member: string): unknown =>
		JSON.parse(present(present(h.prompts.get(member)).split("\n\n").at(-1)))
	expect(payload(OPUS)).toStrictEqual({
		decision: brief.decision,
		requirements: [rule],
		context: [first, second, third],
	})
	expect(brief.context).toStrictEqual([rule, ...records])
	h.add(FABLE, finding("stopped"))
	const question = {
		question: "State?",
		context: [first, rule, rule],
		evidence: records,
	}
	await h.panel.verify({ state: [present(index.A), question] })
	expect(payload(FABLE)).toStrictEqual({
		question: question.question,
		context: [rule],
		evidence: [first, second, third],
	})
})

test("unknown claims cannot bypass self-exclusion", async () => {
	const h = new Panel()
	await h.twoAnswers()
	h.prompts.clear()
	for (const ids of [["C9"], []]) {
		await expect(h.panel.verify({ risk: [ids, check()] })).rejects.toThrow(
			/claim/u,
		)
	}
	expect(h.prompts.size).toBe(0)
})

test("timeout preserves later answers and reports each failure", async () => {
	const h = new Panel()
	const slow = h.add(OPUS, null)
	h.add(ASTRA, "first")
	h.add(FABLE, new Error("quota"))
	h.add(SOL, "second")
	const [, missing] = await h.discover()
	expect(h.sortedChoices()).toStrictEqual(["first", "second"])
	expect(slow.cancelled).toBe(true)
	expect(slow.waits).toStrictEqual([480, 1])
	expect(missing[FABLE]).toContain("council-fable-job")
	expect(JSON.stringify(missing)).not.toContain("quota")
	expect(missing[OPUS]).toContain("deadline")
})

test("healthy partial panel can finish after four minutes", async () => {
	const h = new Panel()
	for (const [i, seconds] of [255, 263, 278].entries()) {
		const member = present(MEMBERS[i])
		h.add(member, null).wait = async (options): Promise<unknown> => {
			if (options.timeout < seconds) throw timeout()
			return proposal(member)
		}
	}
	const [, missing] = await h.discover(3)
	expect(missing).toStrictEqual({})
	const expected = MEMBERS.slice(0, 3)
	expect(h.dispatched).toStrictEqual(expected)
	expected.sort()
	expect(h.sortedChoices()).toStrictEqual(expected)
	expect([...h.profiles]).toStrictEqual(["council-member"])
})

test("quota replacement starts before healthy sibling finishes", async () => {
	const h = new Panel()
	const started = Promise.withResolvers<undefined>()
	const healthy = h.add(OPUS, null)
	const failed = h.add(SOL, new Error("RESOURCE_EXHAUSTED: private"))
	h.add(FABLE, "replacement")
	h.add(ASTRA, "unused")
	healthy.wait = async (): Promise<unknown> => {
		await started.promise
		return proposal("healthy")
	}
	const { spawn } = h
	h.spawn = async (prompt, options): Promise<BridgeHandle> => {
		const handle = await spawn(prompt, options)
		if (present(BY_MODEL[options.model]) === FABLE) started.resolve()
		return handle
	}
	const [index, missing] = await h.discover(2, true)
	expect(Object.keys(index)).toStrictEqual(["A", "B"])
	expect(healthy.cancelled).toBe(false)
	expect(h.dispatched.at(-1)).toBe(FABLE)
	expect([...h.profiles]).toStrictEqual(["council-member-fresh"])
	expect(h.prompts.get(SOL)).toBe(h.prompts.get(FABLE))
	expect(h.prompts.has(ASTRA)).toBe(false)
	expect(missing[SOL]).toContain(failed.id)
	expect(JSON.stringify(missing)).not.toContain("private")
})

test("automatic replacement continues across dispatch and job failures", async () => {
	const h = new Panel()
	const { spawn } = h
	h.spawn = async (prompt, options): Promise<BridgeHandle> => {
		if (present(BY_MODEL[options.model]) === OPUS) {
			throw new Error("HTTP 429: private")
		}
		return spawn(prompt, options)
	}
	h.add(SOL, "healthy")
	h.add(FABLE, new Error("quota exceeded"))
	h.add(ASTRA, "reserve")
	const [index, missing] = await h.discover(2)
	expect(h.dispatched).toStrictEqual([SOL, FABLE, ASTRA])
	expect(Object.keys(index)).toStrictEqual(["A", "B"])
	expect(Object.keys(missing)).toStrictEqual([OPUS, FABLE])
	expect(JSON.stringify(missing)).not.toContain("private")
})

test("simultaneous outages do not concentrate both replacements", async () => {
	const h = new Panel()
	const { spawn } = h
	h.spawn = async (prompt, options): Promise<BridgeHandle> => {
		if ([OPUS, SOL].includes(present(BY_MODEL[options.model]))) {
			throw new Error("Council: model quota exhausted")
		}
		return spawn(prompt, options)
	}
	for (const member of MEMBERS.slice(2)) h.add(member, member)
	const [index] = await h.discover(2)
	expect(Object.keys(index)).toStrictEqual(["A", "B"])
	expect(h.dispatched).toStrictEqual([FABLE, ASTRA])
})

test("one spare does not interrupt two quota retries", async () => {
	const h = new Panel()
	for (const member of MEMBERS) h.add(member, member)
	failLabeledSpawns(h, [OPUS, SOL])
	const [index, missing] = await h.discover(3)
	expect(Object.keys(index)).toHaveLength(3)
	expect(Object.keys(missing)).toStrictEqual([OPUS])
	expect(h.dispatched).toContain(ASTRA)
	expect(h.labels[ASTRA]).toBeUndefined()
})

test("unprotected failure can use a released spare", async () => {
	const h = new Panel()
	for (const member of MEMBERS) h.add(member, member)
	const { spawn } = h
	h.spawn = async (prompt, options): Promise<BridgeHandle> => {
		if (present(BY_MODEL[options.model]) === SOL) {
			throw new Error("quota exceeded")
		}
		return spawn(prompt, options)
	}
	const [index, missing] = await h.discover(3)
	expect(Object.keys(index)).toHaveLength(3)
	expect(Object.keys(missing)).toStrictEqual([SOL])
	expect(h.dispatched.filter((member) => member === ASTRA)).toHaveLength(1)
})

test("two checks share only one eligible backup", async () => {
	const h = new Panel()
	failLabeledSpawns(h, [FABLE, ASTRA])
	h.add(OPUS, proposal("author", "Disputed"))
	h.add(SOL, proposal("eligible backup"))
	await h.discover(2)
	for (const member of [SOL, FABLE, ASTRA]) {
		h.add(member, finding("independent evidence"))
	}
	const disputed = h.claimIds("Disputed")
	const checks: Questions = {
		state: [disputed, check("state")],
		lease: [disputed, check("lease")],
	}
	const [results, gaps] = await h.panel.verify(checks)
	expect(gaps).toStrictEqual({})
	expect(Object.keys(results)).toStrictEqual(Object.keys(checks))
	expect(
		Object.values(results).filter((result) => result.replaced),
	).toHaveLength(1)
	expect(h.dispatched.at(-1)).toBe(SOL)
})

test("exhausted roster never reuses members or weakens quorum", async () => {
	const h = new Panel()
	h.add(OPUS, "only answer")
	for (const member of MEMBERS.slice(1)) {
		h.add(member, new Error("usage_limit_exceeded"))
	}
	const [index, missing] = await h.discover(3)
	expect(h.dispatched.toSorted()).toStrictEqual(MEMBERS.toSorted())
	const failed = Object.keys(missing)
	const expected = MEMBERS.slice(1)
	failed.sort()
	expected.sort()
	expect(failed).toStrictEqual(expected)
	expect(Object.keys(index)).toStrictEqual(["A"])
	await expect(
		h.panel.verify({ state: [present(index.A), check()] }),
	).rejects.toThrow(/at least two/u)
	await expect(h.panel.expand()).rejects.toThrow(/expand/u)
})

test("expansion spends only remaining time on replacements", async () => {
	const h = new Panel()
	const waits: Record<string, number> = {}
	h.wait = async (handles, options): Promise<unknown[]> => {
		const handle = present(handles[0])
		waits[handle.id] = options.timeout
		if (handle.id === `${OPUS}-job`) h.now = 300
		else if (handle.id === `${FABLE}-job`) h.now += 80
		return barrier(handles, options)
	}
	for (const member of MEMBERS) h.add(member, member)
	h.add(FABLE, new Error("Provider unavailable"))
	const [initial] = await h.discover(2)
	// Idle time between batches is not part of discovery.
	h.now += 900
	const [index, missing] = await h.panel.expand()
	expect(waits[`${ASTRA}-job`]).toBe(100)
	expect(index.A).toStrictEqual(initial.A)
	expect(h.choices().C).toBe(ASTRA)
	expect(missing[FABLE]).toContain("Provider unavailable")
})

test("quota failure at deadline does not start a replacement", async () => {
	const h = new Panel()
	h.add(OPUS, "healthy")
	const failure = new Error("quota exceeded")
	const failed = h.add(SOL, failure)
	h.add(FABLE, "too late")
	failed.wait = async (options): Promise<unknown> => {
		h.now += options.timeout
		throw failure
	}
	const [index, missing] = await h.discover(2)
	expect(h.dispatched).toStrictEqual([OPUS, SOL])
	expect(Object.keys(index)).toStrictEqual(["A"])
	expect(missing[SOL]).toContain(failed.id)
})

test("deadline before verifier redispatch keeps the original failed job ID", async () => {
	const h = new Panel()
	for (const member of [OPUS, SOL]) h.add(member, proposal("same claim"))
	const [index] = await h.discover(2)
	const failed = h.add(FABLE, new Error("quota exceeded"))
	h.wait = async (handles, options): Promise<unknown[]> => {
		h.now = 240
		return barrier(handles, options)
	}
	const [, gaps] = await h.panel.verify({ state: [present(index.A), check()] })
	expect(h.dispatched).toStrictEqual([OPUS, SOL, FABLE])
	expect(gaps.state).toContain(failed.id)
})

test("deadline prevents late dispatch even if requesting the full panel", async () => {
	const h = new Panel()
	h.add(OPUS, "done")
	const { spawn } = h
	h.spawn = async (prompt, options): Promise<BridgeHandle> => {
		h.now = 480
		return spawn(prompt, options)
	}
	const [, missing] = await h.discover()
	expect(h.dispatched).toStrictEqual([OPUS])
	for (const member of MEMBERS.slice(1)) {
		expect(missing[member]).toBe("Deadline before dispatch")
	}
})

const structuredErrors: [object, boolean][] = [
	[{ code: 403, message: "quota permissions denied" }, false],
	[{ code: 403, message: "Your credit balance is too low" }, false],
	[
		{
			type: "invalid_request_error",
			message: "Your credit balance is too low to access the Anthropic API",
		},
		true,
	],
	[
		{ type: "invalid_request_error", message: "Missing field: credit balance" },
		false,
	],
	[{ code: "credits_required" }, true],
	[{ type: "overloaded_error" }, true],
	[{ status: "RESOURCE_EXHAUSTED" }, true],
	[{ code: 429 }, true],
	[{ code: "not quota exceeded" }, false],
	[{ code: { toString: "quota exceeded" } }, false],
]
const providerErrors: [string, boolean][] = [
	...structuredErrors.map(([error, recover]): [string, boolean] => [
		`[provider/model] ${JSON.stringify({ error })}`,
		recover,
	]),
	["403: quota permissions denied", false],
	["[provider/model] HTTP 403: quota exceeded", false],
	["Failed to fetch quota information", false],
	["Check rate limit settings for request 429", false],
	["HTTP 429: try again later", true],
	["[provider/model] 503: try again later", true],
	["Usage limit exceeded", true],
	[
		"You have hit your ChatGPT usage limit (plus plan). Try again in ~5 min.",
		true,
	],
	["You have hit your usage limit", true],
	[
		"You exceeded your current quota, please check your plan and billing details",
		true,
	],
	["Weekly usage quota has been exhausted", true],
	["Quota reached", true],
	["Out of credits", true],
	["Insufficient balance", true],
	["Your credit balance is too low to access the Anthropic API", true],
	[
		"HTTP 400: Your credit balance is too low to access the Anthropic API",
		true,
	],
	[
		'400 {"error":{"type":"invalid_request_error","message":"Your credit balance is too low"}}',
		true,
	],
	["HTTP 402: Insufficient credits", true],
	["HTTP 402: Subscription required to access this endpoint", false],
	["HTTP 400: invalid quota settings", false],
	["HTTP 400: malformed input: out of credits", false],
	["HTTP 403: Your credit balance is too low", false],
	["HTTP 403: cannot check insufficient balance alerts", false],
	["Rate or usage limit", true],
	["Rate limit reached", true],
	["Council: model quota exhausted", true],
]

test.each(providerErrors)(
	"only confirmed provider failures spend a spare: %s",
	async (message, recover) => {
		const h = new Panel()
		h.add(OPUS, "healthy")
		const failed = h.add(SOL, new Error(message))
		h.add(FABLE, "substitute")
		const [index, missing] = await h.discover(2)
		expect(Object.keys(index)).toHaveLength(1 + Number(recover))
		expect(h.dispatched.includes(FABLE)).toBe(recover)
		expect(missing[SOL]).toContain(failed.id)
		expect(recover || !present(missing[SOL]).includes(message)).toBe(true)
		expect(JSON.stringify(missing)).not.toContain("permissions")
	},
)

test("reply text and unrelated failures do not trigger replacements", async () => {
	const h = new Panel()
	h.add(OPUS, {
		error: "quota exceeded",
		name: "Error",
		message: "quota exceeded",
	})
	h.add(SOL, new Error("cancelled"))
	h.add(FABLE, { ...proposal("quota"), exposed: true })
	const [index] = await h.discover(3, true)
	expect(index).toStrictEqual({})
	expect(h.dispatched).toStrictEqual([OPUS, SOL, FABLE])
	expect([...h.profiles]).toStrictEqual(["council-member-fresh"])
})

test("stalled member cannot extend the discovery deadline", async () => {
	const h = new Panel()
	h.add(OPUS, "first")
	const slow = h.add(SOL, null)
	h.add(FABLE, "replacement")
	h.wait = async (handles, options): Promise<unknown[]> => {
		if (handles[0] === slow) h.now += options.timeout
		return barrier(handles, options)
	}
	const [index, missing] = await h.discover(2)
	expect(h.now).toBe(480)
	expect(missing[SOL]).toContain(slow.id)
	expect(slow.cancelled).toBe(true)
	expect(h.dispatched).toStrictEqual([OPUS, SOL])
	await expect(
		h.panel.verify({ state: [present(index.A), check()] }),
	).rejects.toThrow(/at least two/u)
	await expect(h.panel.expand()).rejects.toThrow(/expand/u)
	expect(h.choices().A).toBe("first")
})

test.each([OPUS, FABLE])(
	"consumed reports survive sibling timeout: %s",
	async (slow) => {
		const h = new Panel()
		h.wait = snapshotWait
		for (const member of MEMBERS.slice(0, 3)) {
			h.add(member, member === slow ? null : proposal(member))
		}
		const [, missing] = await h.discover(3)
		const expected = MEMBERS.slice(0, 3).filter((member) => member !== slow)
		expected.sort()
		expect(h.sortedChoices()).toStrictEqual(expected)
		expect(Object.keys(missing)).toStrictEqual([slow])
		expect(h.members.get(slow)?.cancelled).toBe(true)
	},
)

test("malformed snapshot does not lose another verifier's evidence", async () => {
	const h = new Panel()
	h.wait = snapshotWait
	for (const member of [OPUS, SOL]) h.add(member, proposal(member))
	const [index] = await h.discover(2)
	h.add(FABLE, new SyntaxError("invalid"))
	h.add(ASTRA, finding("running"))
	const [results, gaps] = await h.panel.verify({
		state: [present(index.A), check("state")],
		lease: [present(index.A), check("lease")],
	})
	expect(Object.values(results)).toHaveLength(1)
	const result = present(Object.values(results)[0])
	expect(h.panel.evidence(present(result.evidence[0]))).toStrictEqual(
		record("running"),
	)
	expect(Object.values(gaps)[0]).toContain("Malformed JSON")
})

test("timeout results do not disclose provider diagnostics", async () => {
	const h = new Panel()
	h.add(OPUS, "done")
	h.wait = async (handles): Promise<unknown[]> =>
		handles.map(() => timeout("private diagnostic"))
	const [, missing] = await h.discover(2, true)
	expect(missing[OPUS]).toContain("council-opus-job")
	expect(JSON.stringify(missing)).not.toContain("private diagnostic")
})

test("empty verification does not use up the batch", async () => {
	const h = new Panel()
	const index = await h.twoAnswers()
	await expect(h.panel.verify({})).resolves.toStrictEqual([{}, {}])
	const [results, gaps] = await h.panel.verify({
		risk: [present(index.A), check()],
	})
	expect(gaps).toStrictEqual({})
	expect(results.risk?.state).toBe("observed")
})

test("unconfirmed cancellation names the live job", async () => {
	const h = new Panel()
	const slow = h.add(OPUS, null)
	slow.cancel = async (): Promise<boolean> => false
	const [, missing] = await h.discover()
	expect(missing[OPUS]).toContain(slow.id)
	expect(missing[OPUS]).toContain("unconfirmed")
})

test("status failure cannot leak diagnostics or confirm cancellation", async () => {
	const h = new Panel()
	const slow = h.add(OPUS, null)
	slow.cancel = async (): Promise<boolean> => {
		throw new Error("private cancel error")
	}
	slow.status = async (): Promise<string> => {
		throw new Error("private status error")
	}
	const [, missing] = await h.discover()
	expect(missing[OPUS]).toContain("stop unconfirmed")
	expect(missing[OPUS]).toContain("status unavailable")
	expect(missing[OPUS]).not.toContain("private")
})

test("completed answer survives cancellation race", async () => {
	const h = new Panel()
	const slow = h.add(OPUS, null)
	slow.cancel = async (): Promise<boolean> => {
		slow.result = proposal("finished")
		return false
	}
	const [, missing] = await h.discover()
	expect(Object.values(h.choices())).toStrictEqual(["finished"])
	expect(missing[OPUS]).toBeUndefined()
})

const failedWait: Wait = async () => {
	throw new Error("private bridge diagnostic")
}

test("failed barrier does not pass for a completed round", async () => {
	const h = new Panel()
	h.wait = failedWait
	h.add(SOL, "done")
	const [, missing] = await h.discover()
	expect(h.choices().A).toBe("done")
	expect(missing.barrier).toBe("Discovery barrier failed")
})

test("failed barrier does not spend a spare even on a fallback quota error", async () => {
	const h = new Panel()
	h.wait = failedWait
	h.add(OPUS, new Error("quota exceeded"))
	h.add(SOL, "done")
	const [, missing] = await h.discover(2)
	expect(missing.barrier).toBe("Discovery barrier failed")
	expect(h.dispatched).toStrictEqual([OPUS, SOL])
})

test("barrier error cannot overwrite an unassigned check", async () => {
	const h = new Panel()
	h.wait = failedWait
	for (const member of [OPUS, SOL]) h.add(member, proposal("hold"))
	const [index] = await h.discover()
	const extra = h.panel.addClaim("Separate fact", "Changes decision")
	h.verifierReply("Independent result")
	const [findings, gaps] = await h.panel.verify({
		barrier: [present(index.A), check()],
		extra: [[extra], check("Other fact?")],
	})
	expect(findings.extra?.state).toBe("observed")
	expect(gaps.barrier).toContain("No independent verifier")
	expect(Object.values(gaps)).toContain("Verification barrier failed")
	expect(JSON.stringify(gaps)).not.toContain("private bridge diagnostic")
	expect(h.panel.claim("C1").checks.barrier?.limitations).toStrictEqual([
		present(gaps.barrier),
	])
})

test("empty and failed answers do not form a panel", async () => {
	const h = new Panel()
	h.add(OPUS, "one")
	h.add(SOL, "  ")
	h.add(ASTRA, new Error("quota"))
	const [index, missing] = await h.discover()
	expect(Object.values(h.choices())).toStrictEqual(["one"])
	expect(missing[SOL]).toContain("invalid reply")
	await expect(
		h.panel.verify({ risk: [present(index.A), check("Which outcome?")] }),
	).rejects.toThrow(/at least two/u)
})

test("only complete findings count even with one observation", async () => {
	const h = new Panel()
	await h.twoAnswers()
	h.verifierReply(record("partial"))
	const [results, gaps] = await h.panel.verify({ risk: [["C1"], check()] })
	expect(results).toStrictEqual({})
	expect(gaps.risk).toContain("invalid reply")
	expect(h.panel.unresolved()).toContain("C1")
})

test("verdict instead of observation cannot resolve a claim", async () => {
	const h = new Panel()
	const index = await h.twoAnswers()
	h.verifierReply({ ...finding("unclear"), status: "verified" })
	const [results, gaps] = await h.panel.verify({
		risk: [present(index.A), check()],
	})
	expect(results).toStrictEqual({})
	expect(gaps.risk).toContain("invalid reply")
	const cid = present(index.A?.[0])
	expect(h.panel.unresolved()).toContain(cid)
	const attempt = present(h.panel.claim(cid).checks.risk)
	expect(attempt.state).toBe("failed")
	expect(attempt.limitations[0]).toContain("invalid reply")
})

test("verifier replacement is blind, unique and within deadline", async () => {
	const h = new Panel()
	h.add(OPUS, proposal("secret proposal", "Disputed"))
	h.add(SOL, proposal("secret proposal"))
	await h.discover(2, true)
	const disputed = h.claimIds("Disputed")
	const failed = h.add(FABLE, new Error("rate limited: private"))
	h.add(ASTRA, finding("first"))
	const replacement = h.add(SOL, finding("independent"))
	const wait = failed.wait.bind(failed)
	failed.wait = async (options): Promise<unknown> => {
		h.now += 200
		return wait(options)
	}
	const checks: Questions = {
		state: [disputed, check("state")],
		lease: [disputed, check("lease")],
	}
	const [results, gaps] = await h.panel.verify(checks)
	expect(failed.waits).toStrictEqual([240])
	expect(replacement.waits).toStrictEqual([40])
	const expected = [...MEMBERS, SOL]
	expected.sort()
	expect(gaps).toStrictEqual({})
	expect(Object.keys(results)).toStrictEqual(Object.keys(checks))
	expect(h.dispatched.toSorted()).toStrictEqual(expected)
	expect([...h.profiles]).toStrictEqual(["council-member-fresh"])
	expect(h.prompts.get(FABLE)).toStrictEqual(h.prompts.get(SOL))
	expect(h.prompts.get(SOL)).not.toContain("secret proposal")
	const recovered = Object.values(results).filter((result) => result.replaced)
	expect(recovered).toHaveLength(1)
	expect(recovered[0]?.replaced).toContain(failed.id)
	expect(JSON.stringify(results)).not.toContain("private")
	expect(h.panel.evidence(present(recovered[0]?.evidence[0]))).toStrictEqual(
		record("independent"),
	)
})

test("inconclusive replacement keeps failed attempt in gap", async () => {
	const h = new Panel()
	for (const member of [OPUS, SOL]) h.add(member, proposal("same claim"))
	const [index] = await h.discover(2)
	const failed = h.add(FABLE, new Error("HTTP 429: private diagnostic"))
	h.add(ASTRA, { observations: [], limitations: ["offline"] })
	const [results, gaps] = await h.panel.verify({
		risk: [present(index.A), check()],
	})
	expect(results).toStrictEqual({})
	expect(gaps.risk).toContain(failed.id)
	expect(gaps.risk).toContain("offline")
	expect(gaps.risk).not.toContain("private")
	const saved = h.panel.claim(present(index.A?.[0])).checks.risk
	expect(saved).toMatchObject({ limitations: ["offline"] })
	expect(saved && "replaced" in saved && saved.replaced).toContain(failed.id)
})

test("exhausted verifiers never fall back to claim authors", async () => {
	const h = new Panel()
	for (const member of [OPUS, SOL]) h.add(member, proposal("same claim"))
	const [index] = await h.discover(2)
	for (const member of MEMBERS.slice(2)) {
		h.add(member, new Error("insufficient_quota"))
	}
	const [results, gaps] = await h.panel.verify({
		state: [present(index.A), check()],
	})
	expect(results).toStrictEqual({})
	expect(h.labels[present(h.dispatched.at(-1))]).toBeUndefined()
	expect(h.dispatched.toSorted()).toStrictEqual(MEMBERS.toSorted())
	for (const member of MEMBERS.slice(2)) {
		expect(gaps.state).toContain(`${member}-job`)
	}
	expect(h.panel.claim("C1").checks.state?.state).toBe("failed")
})

test("missing verifier identified even without a job ID", async () => {
	const h = new Panel()
	for (const member of [OPUS, SOL]) h.add(member, proposal("hold"))
	const [index] = await h.discover(2)
	const [, gaps] = await h.panel.verify({ risk: [present(index.A), check()] })
	expect(gaps.risk).toContain(FABLE)
	expect(h.panel.claim("C1").checks.risk?.limitations).toStrictEqual([
		present(gaps.risk),
	])
})

test("failed check keeps job ID without provider diagnostics", async () => {
	const h = new Panel()
	const index = await h.twoAnswers()
	h.verifierReply(new Error("private diagnostic"))
	await h.panel.verify({ risk: [present(index.A), check()] })
	const attempt = present(h.panel.claim("C1").checks.risk)
	expect(attempt.limitations[0]).toContain("-job")
	expect(JSON.stringify(attempt)).not.toContain("private diagnostic")
})

test("unconfirmed verifier stop stays visible on the claim", async () => {
	const h = new Panel()
	const index = await h.twoAnswers()
	for (const member of h.members.keys()) {
		h.add(member, null).cancel = async (): Promise<boolean> => false
	}
	await h.panel.verify({ risk: [present(index.A), check()] })
	expect(h.panel.claim("C1").checks.risk?.limitations[0]).toContain(
		"-job: stop unconfirmed",
	)
})

test("malformed reply does not cancel pending siblings early", async () => {
	const h = new Panel()
	h.add(OPUS, new SyntaxError("invalid"))
	const pending = h.add(SOL, null)
	h.add(ASTRA, "ready")
	pending.wait = async (options): Promise<unknown> => {
		if (options.timeout <= 0 || pending.cancelled) throw timeout()
		return proposal("eventual")
	}
	const [, missing] = await h.discover()
	expect(h.sortedChoices()).toStrictEqual(["eventual", "ready"])
	expect(pending.cancelled).toBe(false)
	expect(missing[OPUS]).toContain("Malformed JSON")
})

test("verifier gets the question not the proposals", async () => {
	const h = new Panel()
	h.add(OPUS, "Choose red")
	h.add(SOL, "Choose blue")
	const [index] = await h.discover()
	const author = present(
		Object.values(index).find((claims) =>
			h.panel.claim(present(claims[0])).claim.includes("opus"),
		),
	)
	h.prompts.clear()
	h.add(SOL, "green")
	const [findings, missing] = await h.panel.verify({
		color: [author, check("What color?")],
	})
	expect(
		h.panel.evidence(present(findings.color?.evidence[0])).observation,
	).toBe("green")
	expect(missing).toStrictEqual({})
	expect([...h.prompts.keys()]).toStrictEqual([SOL])
	const prompt = present(h.prompts.get(SOL))
	const data = present(prompt.split("\n\n").at(-1))
	expect(JSON.parse(data)).toStrictEqual(check("What color?"))
	for (const text of [...Object.values(h.choices()), OPUS]) {
		expect(prompt).not.toContain(text)
	}
})

test("reassigns an earlier check to cover all three claims", async () => {
	const h = new Panel()
	for (const member of [OPUS, SOL, ASTRA]) h.add(member, member)
	const [index] = await h.discover()
	const [findings, missing] = await h.panel.verify({
		first: [present(index.C), check("Which operation failed?")],
		second: [present(index.B), check("Was the write durable?")],
		third: [present(index.B), check("Did the read succeed?")],
	})
	expect(missing).toStrictEqual({})
	expect(Object.keys(findings)).toStrictEqual(["first", "second", "third"])
	const [first, second, third] = Object.values(findings).map(
		(result) => h.panel.evidence(present(result.evidence[0])).observation,
	)
	const answers = h.choices()
	expect(first).toBe(answers.B)
	const otherObservations = [present(second), present(third)]
	const expected = [present(answers.A), present(answers.C)]
	otherObservations.sort()
	expected.sort()
	expect(otherObservations).toStrictEqual(expected)
})

test("shared claim returns to chair instead of self review", async () => {
	const h = new Panel()
	h.add(OPUS, proposal("one"))
	h.add(SOL, proposal("two"))
	const [index] = await h.discover()
	expect(index.A).toStrictEqual(index.B)
	const [findings, missing] = await h.panel.verify({
		risk: [present(index.A), check()],
	})
	expect(findings).toStrictEqual({})
	expect(missing.risk).toContain("No independent verifier")
	expect(h.panel.claim("C1").checks.risk?.state).toBe("unassigned")
})

test("reserved verifier can disprove a shared premise", async () => {
	const h = new Panel()
	for (const member of [OPUS, SOL]) {
		h.add(member, proposal("release", "Empty means done"))
	}
	h.add(FABLE, finding("Read failed; worker running"))
	const [index] = await h.discover(2)
	expect(h.dispatched).toStrictEqual([OPUS, SOL])
	expect([...h.prompts.keys()]).toStrictEqual([OPUS, SOL])
	h.prompts.clear()
	const [results, gaps] = await h.panel.verify({
		state: [present(index.A), check()],
	})
	expect(gaps).toStrictEqual({})
	expect(h.dispatched.at(-1)).toBe(FABLE)
	expect(h.panel.unresolved()).toContain("C1")
	h.panel.assess("C1", "contradicted", "Read failed", {
		evidence: present(results.state).evidence,
	})
	expect(h.panel.unresolved()).toStrictEqual([])
	await expect(
		h.panel.verify({ again: [present(index.A), check()] }),
	).rejects.toThrow(/batch/u)
})

test("expansion preserves IDs and never retries unavailable members", async () => {
	const h = new Panel()
	h.add(OPUS, "one")
	h.add(FABLE, "two")
	h.add(ASTRA, "three")
	const [index, missing] = await h.discover(2)
	expect(h.dispatched).toStrictEqual([OPUS, SOL, FABLE])
	expect(missing[SOL]).toContain("Provider unavailable")
	expect(Object.keys(index)).toStrictEqual(["A", "B"])
	h.prompts.clear()
	h.add(SOL, "retry")
	const [expanded] = await h.panel.expand()
	expect([...h.prompts.keys()]).toStrictEqual([ASTRA])
	for (const [label, claims] of Object.entries(index)) {
		expect(expanded[label]).toStrictEqual(claims)
	}
	expect(h.sortedChoices()).toStrictEqual(["one", "three", "two"])
	await expect(h.panel.expand(MEMBERS.length - 3)).rejects.toThrow(/expand/u)
})

test("new corroboration reopens only the repeated claim", async () => {
	const h = new Panel()
	h.add(OPUS, proposal("one", "First"))
	h.add(SOL, proposal("two", "Second"))
	const [index] = await h.discover(2)
	for (const ids of Object.values(index)) {
		const cid = present(ids[0])
		h.panel.assess(cid, "supported", "Registry read", { evidence: ["E1"] })
		h.panel.rate(cid, "Read only", "pass", [cid])
	}
	h.add(FABLE, proposal("three", "First"))
	const [expanded] = await h.panel.expand()
	const reopened = present(expanded.C?.[0])
	expect(h.panel.unresolved()).toStrictEqual([reopened])
	for (const ids of Object.values(index)) {
		const cid = present(ids[0])
		expect(h.panel.scorecard(cid)["Read only"]).toBe(
			cid === reopened ? "unknown" : "pass",
		)
	}
})

test("failed check preserves limits and missing requirement", async () => {
	const h = new Panel()
	const index = await h.twoAnswers()
	const eid = h.panel.observe(record())
	h.panel.assess("C1", "supported", "Registry read", { evidence: [eid] })
	h.panel.rate("hold", "Read only", "pass", ["C1"])
	h.verifierReply({ observations: [], limitations: ["offline"] })
	const [results, gaps] = await h.panel.verify({
		state: [present(index.A), check()],
	})
	expect(results).toStrictEqual({})
	expect(gaps.state).toContain("offline")
	const result = present(h.panel.claim("C1").checks.state)
	expect(result.state).toBe("inconclusive")
	expect(result.limitations).toContain("offline")
	expect(h.panel.unresolved()).toContain("C1")
	expect(h.panel.scorecard("hold")["Read only"]).toBe("unknown")
	expect(() => {
		h.panel.assess("C1", "supported", "No errors")
	}).toThrow(/evidence/u)
})

test("empty check retains why claim is unresolved", async () => {
	const h = new Panel()
	const index = await h.twoAnswers()
	h.verifierReply({ observations: [], limitations: [] })
	const [, gaps] = await h.panel.verify({ state: [present(index.A), check()] })
	const saved = present(h.panel.claim("C1").checks.state)
	expect(saved.state).toBe("inconclusive")
	expect(saved.limitations).toStrictEqual(["No observation"])
	expect(gaps.state).toBe("No observation")
})

test("scoped assertions keep their own impacts and sources", async () => {
	const h = new Panel()
	for (const [member, version] of [
		[OPUS, "v1"],
		[SOL, "v2"],
	] as const) {
		const answer = proposal(version)
		Object.assign(answer.claims[0], {
			evidence: record(undefined, undefined, version),
			impact: version,
		})
		h.add(member, answer)
	}
	const [index] = await h.discover()
	expect(index.A).not.toStrictEqual(index.B)
	for (const [label, ids] of Object.entries(index)) {
		const cid = present(ids[0])
		const item = present(h.panel.claim(cid).assertions[0])
		expect(item.author).toBe(label)
		expect(item.impact).toBe(present(h.choices()[label]))
		expect(h.panel.evidence(present(item.evidence)).version).toBe(item.impact)
	}
})

test("same revision different candidates keep separate verdicts", async () => {
	const h = new Panel()
	for (const [member, scope] of [
		[OPUS, "J"],
		[SOL, "K"],
	] as const) {
		const answer = proposal(scope)
		Object.assign(answer.claims[0], { scope, impact: `Hold ${scope}` })
		h.add(member, answer)
	}
	const [index] = await h.discover()
	h.panel.assess(present(index.A?.[0]), "supported", "Registry read", {
		evidence: ["E1"],
	})
	expect(h.panel.unresolved()).toStrictEqual([present(index.B?.[0])])
	for (const [label, ids] of Object.entries(index)) {
		const cid = present(ids[0])
		const claim = h.panel.claim(cid)
		expect(claim.scope).toBe(present(h.choices()[label]))
		expect(present(claim.assertions[0]).impact).toBe(`Hold ${claim.scope}`)
	}
})

test.each([
	[" Unknown ", "r1"],
	["worker W", "UNKNOWN "],
])(
	"unknown scope or version cannot link unrelated assertions: %s, %s",
	async (scope, version) => {
		const h = new Panel()
		for (const member of [OPUS, SOL]) {
			const answer = proposal("hold")
			Object.assign(answer.claims[0], {
				scope,
				evidence: record(undefined, undefined, version),
			})
			h.add(member, answer)
		}
		const [index] = await h.discover(2)
		expect(index.A).not.toStrictEqual(index.B)
	},
)

test("forecast does not merge with fact or clear a hard gate", async () => {
	const h = new Panel()
	const forecast = proposal("expect")
	forecast.claims[0].type = "prediction"
	h.add(OPUS, forecast)
	h.add(SOL, proposal("observed"))
	const [index] = await h.discover()
	expect(index.A).not.toStrictEqual(index.B)
	for (const ids of Object.values(index)) {
		h.panel.assess(present(ids[0]), "supported", "Basis", { evidence: ["E1"] })
	}
	const forecastLabel = present(
		Object.entries(h.choices()).find(([, choice]) => choice === "expect"),
	)
	const cid = present(index[forecastLabel[0]]?.[0])
	expect(() => {
		h.panel.rate("cache", "Read only", "pass", [cid])
	}).toThrow(/fact/u)
})

test("overview omits records and tracks invalidation", async () => {
	const h = new Panel()
	await h.twoAnswers()
	h.panel.assess("C1", "supported", "Registry read", { evidence: ["E1"] })
	expect(h.panel.overview()).toStrictEqual({
		C2: ["fact", "worker W", h.panel.claim("C2").claim],
	})
	h.panel.invalidate("E1")
	expect(h.panel.overview().C1).toBeDefined()
	expect(h.panel.claim("C1").assertions[0]?.evidence).toBe("E1")
})

test("assessment errors explain evidence without changing a rating", async () => {
	const h = new Panel()
	await h.twoAnswers()
	h.panel.assess("C1", "supported", "Registry read", { evidence: ["E1"] })
	h.panel.rate("hold", "Read only", "pass", ["C1"])
	const args = ["C1", "contradicted", "Other evidence"] as const
	for (const bad of [
		["E2"],
		{ evidence: "E2" },
		{ evidence: [record()] },
		{ evidence: null },
	]) {
		expect(() => {
			Reflect.apply(h.panel.assess.bind(h.panel), h.panel, [...args, bad])
		}).toThrow(/C1.*options object.*evidence:/u)
	}
	expect(() => {
		h.panel.assess(...args, { evidence: ["E99"] })
	}).toThrow(/C1.*evidence.*E99/u)
	expect(h.panel.eligibleFacts()).toStrictEqual({ C1: "supported" })
	expect(h.panel.scorecard("hold")["Read only"]).toBe("pass")
})

test("eligible facts and rating errors follow current assessments", async () => {
	const h = new Panel()
	await h.twoAnswers()
	const opinion = h.panel.addClaim("Worth it", "Preference", {
		kind: "judgment",
	})
	h.panel.assess(opinion, "supported", "Opinion", { evidence: ["E2"] })
	h.panel.assess("C1", "contradicted", "Trace", { evidence: ["E1"] })
	h.panel.assess("C2", "set aside", "Irrelevant")
	expect(h.panel.eligibleFacts()).toStrictEqual({ C1: "contradicted" })
	expect(() => {
		h.panel.rate("hold", "Read only", "pass", ["C1", "C2", opinion])
	}).toThrow(new RegExp(`C2.*set aside.*${opinion}.*judgment`, "u"))
	expect(h.panel.scorecard("hold")["Read only"]).toBe("unknown")
	h.panel.invalidate("E1")
	expect(h.panel.eligibleFacts()).toStrictEqual({})
	expect(() => {
		h.panel.rate("hold", "Read only", "fail", ["C1"])
	}).toThrow(/C1.*unassessed/u)
})

test("hard gates are independent and reopen on reassessment", async () => {
	const h = new Panel()
	await h.twoAnswers()
	h.panel.assess("C1", "supported", "Disk write", { evidence: ["E1"] })
	h.panel.assess("C2", "contradicted", "RAM only", { evidence: ["E2"] })
	h.panel.rate("disk", "Read only", "fail", ["C1"])
	h.panel.rate("ram", "Read only", "pass", ["C2"])
	expect(h.panel.scorecard("disk")).toStrictEqual({ "Read only": "fail" })
	expect(h.panel.scorecard("ram")).toStrictEqual({ "Read only": "pass" })
	expect(h.panel.scorecard("hybrid")).toStrictEqual({ "Read only": "unknown" })
	h.panel.assess("C2", "supported", "Swap enabled", { evidence: ["E1"] })
	expect(h.panel.scorecard("ram")).toStrictEqual({ "Read only": "unknown" })
	expect(h.panel.scorecard("disk")).toStrictEqual({ "Read only": "fail" })
})

test("unidentified sources cannot be invalidated as a group", async () => {
	const h = new Panel()
	await h.twoAnswers()
	const first = h.panel.observe({ ...record("Read A"), origin: "unknown" })
	const second = h.panel.observe({ ...record("Read B"), origin: "unknown" })
	expect(() => {
		h.panel.groupOrigin("unknown", first, second)
	}).toThrow(/confirmed source/u)
	h.panel.assess("C1", "supported", "First read", { evidence: [first] })
	h.panel.assess("C2", "supported", "Second read", { evidence: [second] })
	expect(h.panel.origins().unknown).toBeUndefined()
	h.panel.invalidate(first)
	expect(h.panel.unresolved()).toStrictEqual(["C1"])
	expect(h.panel.evidence(second).origin).toBe("unknown")
})

test("overlapping aliases reopen independence without merging unknowns", async () => {
	const h = new Panel()
	await h.twoAnswers()
	const read = (origin: string): string =>
		h.panel.observe({ ...record(), origin })
	const registry = read("R7")
	const dashboard = read("dashboard")
	const unknown = read("unknown")
	const other = read("unknown")
	h.panel.groupOrigin("R7", registry, dashboard)
	h.panel.assess("C1", "supported", "Independent", {
		evidence: [registry, unknown],
	})
	h.panel.rate("release", "Read only", "pass", ["C1"])
	h.panel.assess("C2", "supported", "Separate", { evidence: [other] })
	h.panel.groupOrigin("registry", dashboard, unknown)
	expect(h.panel.origins().registry).toStrictEqual([
		registry,
		dashboard,
		unknown,
	])
	expect(h.panel.origins().unknown).toBeUndefined()
	expect(h.panel.unresolved()).toStrictEqual(["C1"])
	expect(h.panel.scorecard("release")).toStrictEqual({ "Read only": "unknown" })
	h.panel.invalidate(...present(h.panel.origins().registry))
	expect(() => h.panel.evidence(registry)).toThrow(/Stale/u)
})

test("regrouping moves all citations of a confirmed source", async () => {
	const h = new Panel()
	await h.twoAnswers()
	const read = (origin: string): string =>
		h.panel.observe({ ...record(), origin })
	const first = read("R7")
	const second = read("R7")
	const dashboard = read("dashboard")
	const host = read("host")
	h.panel.groupOrigin("R7", first, dashboard)
	h.panel.assess("C1", "supported", "Registry read", { evidence: [second] })
	h.panel.rate("hold", "Read only", "pass", ["C1"])
	h.panel.groupOrigin("registry", dashboard, host)
	expect(h.panel.scorecard("hold")).toStrictEqual({ "Read only": "unknown" })
	const later = h.panel.observe({ ...record(), origin: "dashboard" })
	const group = present(h.panel.origins().registry)
	expect(group).toStrictEqual([first, second, dashboard, host, later])
	expect(h.panel.evidence(dashboard).origin).toBe("dashboard")
	h.panel.assess("C1", "supported", "Registry read", { evidence: [second] })
	h.panel.invalidate(...group)
	expect(h.panel.unresolved()).toContain("C1")
	expect(h.panel.origins().registry).toBeUndefined()
	expect(() => h.panel.evidence(second)).toThrow(/Stale/u)
})

test("check and source identifiers that shadow JS properties stay independent", async () => {
	const h = new Panel()
	const index = await h.twoAnswers()
	const key = "__proto__"
	const eid = h.panel.observe({ ...record(), origin: key })
	expect(h.panel.origins()[key]).toStrictEqual([eid])
	const [results, gaps] = await h.panel.verify({
		[key]: [present(index.A), check()],
	})
	expect(gaps).toStrictEqual({})
	expect(results[key]?.state).toBe("observed")
	expect(h.panel.claim("C1").checks[key]).toStrictEqual(results[key])
})

test("opposing claims share one blind check excluding both authors", async () => {
	const h = new Panel()
	h.add(OPUS, proposal("release", "Worker done"))
	h.add(SOL, proposal("retain"))
	h.add(ASTRA, proposal("delay", "Watcher failed"))
	await h.discover()
	const ids = h.panel
		.unresolved()
		.filter((cid) => h.panel.claim(cid).claim.startsWith("Worker"))
	h.prompts.clear()
	h.add(ASTRA, finding("running"))
	const [results, gaps] = await h.panel.verify({ state: [ids, check()] })
	expect(gaps).toStrictEqual({})
	expect([...h.prompts.keys()]).toStrictEqual([ASTRA])
	for (const cid of ids) {
		const claim = h.panel.claim(cid)
		expect(claim.checks.state).toStrictEqual(results.state)
		expect(claim.assessment).toBeNull()
	}
})

test("one primary record can resolve repeated retellings", async () => {
	const h = new Panel()
	for (const member of [OPUS, SOL, FABLE]) {
		const report = proposal("release", "Worker done")
		report.claims[0].evidence = {
			...record("Empty", member),
			kind: "secondhand",
		}
		h.add(member, report)
	}
	h.add(ASTRA, proposal("hold"))
	await h.discover()
	expect(h.panel.origins()["worker registry"]).toHaveLength(4)
	const ids = Object.fromEntries(
		h.panel.unresolved().map((cid) => [h.panel.claim(cid).claim, cid]),
	)
	const active = present(ids["Worker active"]),
		done = present(ids["Worker done"])
	const direct = [present(h.panel.claim(active).assertions[0]?.evidence)]
	h.panel.assess(done, "contradicted", "Read failed", { evidence: direct })
	h.panel.assess(active, "supported", "Direct status", { evidence: direct })
	expect(h.panel.claim(done).assessment?.verdict).toBe("contradicted")
	const reports = h.panel.claim(done).assertions
	const authors = Object.entries(h.choices())
		.filter(([, choice]) => choice === "release")
		.map(([label]) => label)
	expect(reports.map((a) => a.author)).toStrictEqual(authors)
	expect(h.panel.unresolved()).toStrictEqual([])
})

test("removing a gate preserves shared facts and remaining ratings", async () => {
	const h = new Panel()
	await h.twoAnswers()
	h.panel.revise(["Read only", "No network"])
	const cid = h.panel.addClaim("Writes to remote storage", "Violates both")
	const eid = h.panel.observe(record("Network trace: remote write"))
	h.panel.assess(cid, "supported", "Trace", { evidence: [eid] })
	for (const requirement of ["Read only", "No network"]) {
		h.panel.rate("sync", requirement, "fail", [cid])
	}
	h.panel.revise(["No network"])
	expect(h.panel.scorecard("sync")).toStrictEqual({ "No network": "fail" })
	h.panel.revise(["Read only", "No network"])
	expect(h.panel.scorecard("sync")).toStrictEqual({
		"No network": "fail",
		"Read only": "unknown",
	})
})

test("new revision reopens only dependent decisions", async () => {
	const h = new Panel()
	await h.twoAnswers()
	const old = h.panel.observe(record("Writes enabled", "docs", "v1"))
	const current = h.panel.observe(record("Writes disabled", "runtime", "v2"))
	h.panel.assess("C1", "contradicted", "v2 behavior", { evidence: [current] })
	h.panel.rate("v2", "Read only", "pass", ["C1"])
	h.panel.assess("C2", "supported", "v1 docs", { evidence: [old] })
	h.panel.rate("v1", "Read only", "fail", ["C2"])
	expect(h.panel.scorecard("v1")).toStrictEqual({ "Read only": "fail" })
	h.panel.invalidate(old)
	expect(h.panel.unresolved()).toStrictEqual(["C2"])
	expect(h.panel.scorecard("v1")).toStrictEqual({ "Read only": "unknown" })
	expect(h.panel.scorecard("v2")).toStrictEqual({ "Read only": "pass" })
	expect(() => {
		h.panel.assess("C2", "supported", "old", { evidence: [old] })
	}).toThrow(/evidence/u)
	h.panel.revise(["No network"])
	expect(h.panel.scorecard("v2")).toStrictEqual({ "No network": "unknown" })
	expect(h.panel.claim("C1").assessment?.evidence).toStrictEqual([current])
	await expect(h.panel.verify({ state: [["C1"], check()] })).rejects.toThrow(
		/batch/u,
	)
})

test("chair-added fact can settle a requirement", async () => {
	const h = new Panel()
	h.add(OPUS, "Cache")
	h.add(SOL, "Validate")
	await h.discover()
	const gap = h.panel.addClaim("Cache writes to disk", "May violate read-only")
	expect(h.panel.unresolved()).toContain(gap)
	h.panel.assess(gap, "contradicted", "RAM only", {
		evidence: [h.panel.observe(record("RAM only"))],
	})
	h.panel.rate("cache", "Read only", "pass", [gap])
	expect(h.panel.scorecard("cache")).toStrictEqual({ "Read only": "pass" })
	h.panel.assess("C1", "set aside", "Does not affect storage")
	expect(h.panel.unresolved()).not.toContain("C1")
	h.panel.revise(["No network"])
	expect(h.panel.unresolved()).toContain("C1")
	expect(h.panel.unresolved()).not.toContain(gap)
})

test("expansion adds one and reserves an independent check", async () => {
	const h = new Panel()
	for (const member of MEMBERS) h.add(member, proposal("hold"))
	await h.discover(2, true)
	await expect(h.panel.expand(MEMBERS.length - 1)).rejects.toThrow(/expand/u)
	const [expanded] = await h.panel.expand()
	expect(Object.keys(expanded)).toStrictEqual(["A", "B", "C"])
	h.add(ASTRA, finding("lease held"))
	const [results, gaps] = await h.panel.verify({
		lease: [present(expanded.A), check("Lease?")],
	})
	expect(h.dispatched).toStrictEqual(MEMBERS.slice(0, 4))
	expect([...h.profiles]).toStrictEqual(["council-member-fresh"])
	expect(gaps).toStrictEqual({})
	expect(
		h.panel.evidence(present(results.lease?.evidence[0])).observation,
	).toBe("lease held")
})
