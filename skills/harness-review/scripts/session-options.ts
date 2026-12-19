import { statSync } from "node:fs"
import { homedir } from "node:os"
import { basename, join } from "node:path"
import { parseArgs } from "node:util"

import { SUMMARY_LEADS } from "./session-facts.ts"
import { exclusion, localPath } from "./session-paths.ts"
import { microsPerMillisecond, timestamp } from "./session-time.ts"

import type { Scope } from "./session-journal.ts"

const help = `Local OMP triage: metadata and ranked leads, never incident verdicts.

Usage: bun sessions.ts [options] [--full | --inventory-only | --locate ID]
  --project DIR      Project directory including sessions started below it (default cwd)
  --agent-dir DIR    OMP profile directory containing config.yml
  --sessions PATH    Sessions directory or one explicit .jsonl[.gz] file (any cwd)
  --since DATE       Inclusive UTC start (default 14 days before end)
  --until DATE       Exclusive UTC end (default now)
  --exclude GLOB     Skip matching journals; repeatable; skipping a main skips workers
  --current          Include latest session_init metadata from PI_SESSION_FILE
  --full             All leads, inventory, contexts, tools, loads and usage instead of top ${SUMMARY_LEADS}
  --inventory-only   Skip historical journals
  --locate ID        Print only the private local path of one source as a JSON string
  -h, --help         Show this help`

export class InputError extends Error {
	public override name = "InputError"
}

const agentDirectory = (): string => {
	const profile = process.env.OMP_PROFILE ?? process.env.PI_PROFILE
	if (!profile) {
		return process.env.PI_CODING_AGENT_DIR || join(homedir(), ".omp/agent")
	}
	if (basename(profile) !== profile || profile === "." || profile === "..") {
		throw new InputError("invalid profile; specify --agent-dir")
	}
	return join(homedir(), ".omp/profiles", profile, "agent")
}

const parseBound = (value: string): bigint => {
	const bound = timestamp(value)
	if (bound === undefined) {
		throw new InputError("expected an ISO date or timestamp")
	}
	return bound
}

const defaultDays = 14n
const microsPerDay = 86_400_000_000n
const windowBounds = (
	start: string | undefined,
	end: string | undefined,
): Pick<Scope, "since" | "until"> => {
	const until =
		end === undefined
			? BigInt(Date.now()) * microsPerMillisecond
			: parseBound(end)
	const since =
		start === undefined ? until - defaultDays * microsPerDay : parseBound(start)
	if (since >= until) throw new InputError("empty or reversed window")
	return { since, until }
}

export type Options = {
	scope: Scope
	agentDir: string
	full: boolean
	current: boolean | undefined
	inventoryOnly: boolean | undefined
	locate: string | undefined
}
const projectDirectory = (path: string): string => {
	const project = localPath(path)
	if (!statSync(project, { throwIfNoEntry: false })?.isDirectory()) {
		throw new InputError("project must be a directory")
	}
	return project
}

export const options = (): Options | undefined => {
	const { values } = parseArgs({
		args: Bun.argv.slice(2),
		options: {
			project: { type: "string", default: process.cwd() },
			"agent-dir": { type: "string" },
			sessions: { type: "string" },
			since: { type: "string" },
			until: { type: "string" },
			exclude: { type: "string", multiple: true },
			current: { type: "boolean" },
			full: { type: "boolean" },
			"inventory-only": { type: "boolean" },
			locate: { type: "string" },
			help: { type: "boolean", short: "h" },
		},
	})
	if (values.help) {
		console.log(help)
		return undefined
	}
	if (
		[values.full, values["inventory-only"], values.locate !== undefined].filter(
			Boolean,
		).length > 1
	) {
		throw new InputError("choose only one output mode")
	}
	const { since, until } = windowBounds(values.since, values.until)
	const project = projectDirectory(values.project)
	const agentDir = localPath(values["agent-dir"] ?? agentDirectory())
	const sessions = localPath(values.sessions ?? join(agentDir, "sessions"))
	const scope: Scope = {
		project,
		sessions,
		since,
		until,
		exclude: (values.exclude ?? []).map((pattern) => exclusion(pattern)),
	}
	return {
		scope,
		agentDir,
		full: Boolean(values.full),
		current: values.current,
		inventoryOnly: values["inventory-only"],
		locate: values.locate,
	}
}
