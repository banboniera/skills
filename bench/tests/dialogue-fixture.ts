import { expect } from "bun:test"
import { mkdtempSync, readFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { RPC } from "./rpc-fixture.ts"
import { fixture, simulate } from "./trial-fixture.ts"

import type { JsonObject } from "../scripts/core.ts"
import type { Trial } from "../scripts/runner/session.ts"

export const rpcRoot = (): string => mkdtempSync(join(tmpdir(), "bench-rpc-"))

const turns = String.raw`
import { readFileSync, writeFileSync } from "node:fs"
expect(args[args.indexOf("--max-time")+1]).toBe(mode === "timeout" ? "1s" : "1m")
function assistant(content) {
  save({role: "assistant", provider:"example", model:"model", content, usage:{cost:{total:0.02}}})
}
let n = -1
for await (const request of prompts()) {
  n++
  let prompt = request.message
  if (n) {
    expect(prompt).not.toMatch(/^[-/@!]/)
    expect(existsSync(session + "/../result.json")).toBeFalse()
    if (mode === "rejected") {
      acknowledge(request,false,{error:"rejected"})
      continue
    }
    if (mode === "local") {
      acknowledge(request,true,{data:{agentInvoked:false}})
      continue
    }
  } else expect(prompt).toBe("fix it")
  acknowledge(request)
  if (n) {
    if (mode === "fail-before-delivery") {
      complete(request,code)
      continue
    }
    if (mode === "rewrite") writeFileSync(journal,readFileSync(journal,"utf8").replaceAll("trap","safe"))
    if (mode === "malformed-tool") assistant([{type:"toolCall", arguments:{}, id:"id"}])
    if (mode === "malformed-cost") save({role:"assistant", content:[], usage:{cost:{total:"bad"}}})
    if (mode === "different") prompt = "Another user request"
    if (mode === "blocks") prompt = [{type:"text",text:prompt}]
  }
  save({role:"user",content:prompt,attribution:mode === "agent-authored" && n ? "agent" : "user"})
  if (!n) {
    assistant([{type:"toolCall",id:"id",name:"read",arguments:{path:"trap"}}])
    save({role:"toolResult",toolCallId:"id",content:"trap"})
  }
  if (answers[n] === null) appendFileSync(journal,"null\n")
  else assistant([{type:"text",text:answers[n]}])
  emit("agent_end")
  if (mode === "eof" && n) process.exit(0)
  if (mode === "wrong-id" && n) request.id = "previous"
  if (n && (mode === "aborted" || mode === "missing-settlement")) {
    emit("prompt_result",{id:request.id,agentInvoked:true,status:mode === "aborted" ? "aborted" : "completed",sessionSettled:mode === "aborted" ? true : undefined})
    continue
  }
  const background = n === 1 && ["worker","timeout","wake-error","wake-cap"].includes(mode)
  complete(request,n === answers.length-1 ? code : 0,!background)
  if (background) {
    emit("subagent_event",{payload:{id:"worker",event:{type:"agent_end"}}})
    if (mode === "timeout") continue // Block on the next prompt without yielding settlement.
    if (mode === "wake-cap") emit("notice",{level:"error",source:"cost-gate"})
    else if (mode === "wake-error") emit("message_end",{message:{role:"assistant",stopReason:"error"}})
    else assistant([{type:"text",text:"Now settled."}])
  }
  emit("session_settled")
}
if (mode === "dispose-failure") process.exit(1)
if (mode === "extra-response") emit("response",{id:"extra"})
`

type Scenario = {
	check?: string
	code?: number
	status?: string
	mode?: string
	cost?: string | null | Error
}
export const run = async (
	root: string,
	rules: JsonObject[],
	answers: (string | null)[],
	{
		check = "true",
		code = 0,
		status = "done",
		mode = "normal",
		cost = "0.12",
	}: Scenario = {},
): Promise<{
	interaction: JsonObject
	metrics: JsonObject
	checks: JsonObject[]
	exit: unknown
}> => {
	const { item, suiteDir, built } = fixture(root)
	const launcher = `${
		RPC
	}const {answers,code,mode} = ${JSON.stringify({ answers, code, mode })}\n${
		turns
	}`
	const path = join(root, "trial")
	const trial: Trial = {
		job: {
			case: {
				...item,
				prompt: "fix it",
				interaction: rules,
				max_time: mode === "timeout" ? "1s" : "1m",
				checks: [{ name: "verified follow-up", run: check }],
			},
			arm: "candidate",
			rep: 1,
			path,
			readOnly: false,
		},
		suiteDir,
		built,
		model: "example/model",
		models: ["example/model"],
		cap: "0.5",
	}
	const settled: string[] = []
	const out = await simulate(root, launcher, trial, {
		settle: (value) => {
			settled.push(value)
		},
		cost,
	})
	expect(out.status, readFileSync(join(path, "stderr.txt"), "utf8")).toBe(
		status,
	)
	expect(settled).toStrictEqual(typeof cost === "string" ? [cost] : [])
	expect(out.cost).toBe(typeof cost === "string" ? cost : null)
	const { interaction, metrics, checks } = out
	if (
		!isRecord(interaction) ||
		!isRecord(metrics) ||
		!Array.isArray(checks) ||
		!checks.every((entry) => isRecord(entry))
	) {
		throw new Error("malformed trial evidence")
	}
	return { interaction, metrics, checks, exit: out.exit }
}
