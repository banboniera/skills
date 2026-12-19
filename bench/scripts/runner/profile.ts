import { cpSync, mkdirSync, rmSync, writeFileSync } from "node:fs"
import { join } from "node:path"

import { saveJson } from "../core.ts"
import { argv, PORT } from "./sandbox.ts"

import type { JsonObject } from "../core.ts"
import type { Gateway } from "../spend/meter.ts"
import type { Snapshot } from "../suite/profiles.ts"
import type { View } from "./sandbox.ts"

const READ_TOOLS = ["read", "grep", "find", "glob"]
const PRIVATE_MODE = 0o600

const isolationSettings = (readOnly: boolean): JsonObject => ({
	memory: { backend: "off" },
	retry: { modelFallback: false, usageAwareFallback: false },
	computer: { enabled: false },
	lsp: { enabled: false },
	advisor: { enabled: false },
	archive: { enabled: false },
	tier: {
		openai: "none",
		anthropic: "none",
		devin: "none",
		google: "none",
		subagent: "none",
		advisor: "none",
	},
	task: { agentServiceTierOverrides: {}, agentCacheRetentionOverrides: {} },
	providers: { cacheRetention: "short" },
	...(readOnly
		? {
				dev: { autoqa: false },
				compaction: { experimentalContextManagement: false },
				find: { enabled: "on" },
			}
		: undefined),
})

export type Broker = Pick<Gateway, "issue" | "socket" | "revoke" | "exhausted">
export type PricedBroker = Broker & Pick<Gateway, "priced">

export class Profile {
	public readonly readOnly: boolean
	public readonly agent: string
	public readonly sessions: string
	public readonly overlay: string
	public readonly work: string
	public readonly tools: string[] | null
	private readonly modelsFile: string
	public constructor(root: string, built: Snapshot, readOnly: boolean) {
		this.readOnly = readOnly
		this.work = join(root, "work")
		this.agent = join(root, "agent")
		this.modelsFile = join(this.agent, "models.yml")
		this.sessions = join(root, "session")
		this.overlay = join(root, "settings.json")
		this.tools = readOnly ? READ_TOOLS : built.tools
		mkdirSync(this.agent)
		cpSync(built.agentDir, this.agent, { recursive: true })
		mkdirSync(this.sessions)
		saveJson(this.overlay, isolationSettings(readOnly))
	}
	public view(endpoint?: string): View {
		return {
			cwd: this.work,
			rw: [this.work, this.agent, this.sessions],
			ro: [this.overlay],
			env: {
				PI_CODING_AGENT_DIR: this.agent,
				PI_CONFIG_FILES: this.overlay,
				OMP_PROFILE: "",
			},
			...(endpoint ? { relay: { socket: endpoint, port: PORT } } : undefined),
		}
	}
	public command(model: string, endpoint: string, ...args: string[]): string[] {
		const cmd = [
			"omp",
			"--no-title",
			"--session-dir",
			this.sessions,
			"--model",
			model,
		]
		if (this.tools !== null) {
			if (!this.readOnly) cmd.push("--no-tools")
			if (this.tools.length > 0) cmd.push("--tools", this.tools.join(","))
		}
		cmd.push("--mode", "rpc", "--no-ui", ...args)
		return argv(cmd, this.view(endpoint))
	}

	public writeModels(models: string[], token: string): void {
		const providers = [
			...new Set(models.map((model) => model.split("/", 1)[0] ?? "")),
		].sort()
		const options = {
			baseUrl: `http://127.0.0.1:${PORT}`,
			apiKey: token,
			transport: "pi-native",
		}
		const config = {
			providers: Object.fromEntries(providers.map((name) => [name, options])),
		}
		writeFileSync(this.modelsFile, JSON.stringify(config, null, 2), {
			flag: "wx",
			mode: PRIVATE_MODE,
		})
	}

	public revoke(
		broker: Broker,
		token: string,
		recordCost?: (cost: string | null) => void,
	): void {
		try {
			const cost = broker.revoke(token)
			recordCost?.(cost)
		} finally {
			rmSync(this.modelsFile, { force: true })
		}
	}
}
