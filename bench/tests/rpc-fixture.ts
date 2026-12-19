// Executable inside the sandbox: a local OMP stand-in that never contacts a provider.
export const RPC = String.raw`#!/usr/bin/env -S bun --no-install --no-env-file
import { expect } from "bun:test"
import { appendFileSync, existsSync } from "node:fs"

const args = process.argv.slice(2)
expect(args[args.indexOf("--mode") + 1]).toBe("rpc")
expect(args).toContain("--no-ui")
expect(args[args.indexOf("--approval-mode") + 1]).toBe("yolo")
expect(args[args.indexOf("--max-cost") + 1]).toBe("0.5")
const session = args[args.indexOf("--session-dir") + 1]
const journal = session + "/main.jsonl"
expect(existsSync(journal)).toBeFalse()

function emit(type, fields = {}) {
  console.log(JSON.stringify({type, ...fields}))
}
function acknowledge(request, success = true, fields = {}) {
  emit("response", {command: request.type, id: request.id, success, ...fields})
}
async function* prompts() {
  emit("ready", {protocolVersion: 1})
  const setup = ["set_event_filter", "set_subagent_subscription"]
  let trailingNewline = false
  for await (const line of console) {
    expect(trailingNewline).toBeFalse()
    if (!line) {
      trailingNewline = true
      continue
    }
    const request = JSON.parse(line)
    if (setup.length) {
      expect(request.type).toBe(setup.shift())
      if (request.type === "set_event_filter") expect(request).toMatchObject({events:null,messageUpdates:"delta"})
      if (request.type === "set_subagent_subscription") expect(request.level).toBe("events")
      acknowledge(request)
    } else {
      expect(request.type).toBe("prompt")
      yield request
    }
  }
}
function save(message) {
  appendFileSync(journal, JSON.stringify({type: "message", message}) + "\n")
  emit("message_end", {message})
}
function complete(request, code = 0, settled = true) {
  emit("prompt_result", {
    id: request.id, status: code ? "error" : "completed", agentInvoked: true, sessionSettled: settled,
    error: code ? {code: code === 3 ? "cost_cap" : "provider", message: "error"} : undefined
  })
}
`
