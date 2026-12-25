import { errorMessage } from "@oh-my-pi/pi-utils/type-guards"

import { renderFeedback } from "./pr/feedback.ts"
import { assertCleanTree, checkout, fetchRemote } from "./pr/github.ts"

import type { Exec, PrTarget } from "./pr/github.ts"
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

const EXEC_TIMEOUT_MS = 60_000
const PR_URL =
	/^https:\/\/github\.com\/(?<owner>[A-Za-z0-9][A-Za-z0-9-]*)\/(?<repo>[A-Za-z0-9_.-]+)\/pull\/(?<number>[1-9]\d*)\/?(?:[?#][^\s]*)?$/u
const PR_SHORT =
	/^(?<owner>[A-Za-z0-9][A-Za-z0-9-]*)\/(?<repo>[A-Za-z0-9_.-]+)(?:#|\s+)(?<number>[1-9]\d*)$/u

const parsePrTarget = (args: string): PrTarget => {
	const input = args.trim()
	const { owner, repo, number } =
		(PR_URL.exec(input) ?? PR_SHORT.exec(input))?.groups ?? {}
	if (!owner || !repo || !number || repo === "." || repo === "..") {
		throw new Error(
			"Usage: /pr-resolve https://github.com/OWNER/REPO/pull/NUMBER or OWNER/REPO#NUMBER",
		)
	}
	return { owner, repo, number }
}

export default function prResolve(pi: ExtensionAPI): void {
	pi.registerCommand("pr-resolve", {
		description:
			"Fix confirmed PR feedback and failed checks locally. Ask before updating GitHub.",
		handler: async (args, ctx) => {
			try {
				const target = parsePrTarget(args)
				const exec: Exec = async (
					command,
					commandArgs,
					timeout = EXEC_TIMEOUT_MS,
				) => pi.exec(command, commandArgs, { cwd: ctx.cwd, timeout })
				await assertCleanTree(exec)
				const [template, remote] = await Promise.all([
					Bun.file(new URL("pr-resolve.md", import.meta.url)).text(),
					fetchRemote(exec, target),
				])
				const instructions = template
					.trim()
					.replaceAll("NUMBER", target.number)
					.replaceAll("OWNER/REPO", `${target.owner}/${target.repo}`)
				const id = crypto.randomUUID()
				const content = renderFeedback(remote)
				await checkout(exec, target)
				await pi.sendUserMessage(
					`<pr_content id="${id}">\n${content}\n</pr_content id="${id}">\n\n${instructions}`,
				)
			} catch (error) {
				ctx.ui.notify(errorMessage(error), "error")
			}
		},
	})
}
