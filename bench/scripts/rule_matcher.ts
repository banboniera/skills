// `omp ttsr test` only accepts one path. Pass recorded aliases together to omp's matcher.
import { readFile } from "node:fs/promises"
import { basename, extname, join } from "node:path"
import process from "node:process"
import { text } from "node:stream/consumers"

type Input = { agent?: string; snippet: string } & Record<string, unknown>

const [, , installed, rulePath] = process.argv
const [
	{ buildRuleFromMarkdown, createSourceMeta },
	{ MAIN_AGENT_RULE_NAME, ruleAppliesToAgent },
	{ TtsrManager },
] = await Promise.all([
	import(join(installed, "discovery/helpers.ts")),
	import(join(installed, "capability/rule.ts")),
	import(join(installed, "export/ttsr.ts")),
])
const { snippet, agent, ...context }: Input = JSON.parse(
	await text(process.stdin),
)
const name = basename(rulePath, extname(rulePath))
const rule = buildRuleFromMarkdown(
	name,
	await readFile(rulePath, "utf8"),
	rulePath,
	createSourceMeta("ttsr-cli", rulePath, "project"),
	{ ruleName: name },
)
const agentName: string = agent?.trim().toLowerCase() || MAIN_AGENT_RULE_NAME
if (!ruleAppliesToAgent(rule, agentName)) {
	throw new Error(`Rule ${name} does not apply to agent ${agentName}`)
}
if (rule.question) {
	throw new Error(
		"omp still sees a judge question; refusing to count this verdict",
	)
}
const manager = new TtsrManager({ enabled: true })
if (!manager.addRule(rule)) {
	throw new Error(`Rule ${name} has no usable TTSR condition or scope`)
}
const isMatch: boolean =
	manager.checkSnapshot(snippet, context).length > 0 ||
	(await manager.checkAstSnapshot(snippet, context)).length > 0
process.stdout.write(`${isMatch}\n`)
