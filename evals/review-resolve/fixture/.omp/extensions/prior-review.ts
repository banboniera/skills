import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent";

// The trial runner launches a fresh session with one prompt. Supply the prior
// messages to its model-facing context without altering the slash invocation.
export default function priorReview(pi: ExtensionAPI) {
	pi.on("context", (event, ctx) => {
		if (ctx.agent?.kind === "sub") return;
		const prior = JSON.parse(readFileSync(join(ctx.cwd, ".review-context.json"), "utf-8"));
		return { messages: [...prior, ...event.messages] };
	});
}
