import process from "node:process"

import {
	AuthGatewayClientTable,
	createAuthGatewayRouter,
	hashAuthGatewayToken,
	serveAuthGatewayStdio,
} from "@oh-my-pi/pi-ai/auth-gateway"
import { toPiNativeModelSpec } from "@oh-my-pi/pi-catalog/discovery/pi-native"
import { getModelPricingStatus } from "@oh-my-pi/pi-catalog/models"
import { ModelRegistry } from "@oh-my-pi/pi-coding-agent/config/model-registry"
import { claimRpcInput } from "@oh-my-pi/pi-coding-agent/modes/rpc/rpc-input"
import {
	discoverAuthStorage,
	loadCliExtensionProviders,
	Settings,
} from "@oh-my-pi/pi-coding-agent/sdk"
import {
	cfgRetryModelFallback,
	cfgRetryUsageAwareFallback,
} from "@oh-my-pi/pi-coding-agent/session/settings"

import { fingerprint } from "../core.ts"
import { MODELS } from "./host.ts"

import type { Model } from "@oh-my-pi/pi-ai"

const GOOGLE_SEGMENT = 65_536

// Only the host meter owns these pipes. Keep trial files out of discovery.
const input = claimRpcInput()
const cwd = process.cwd()
const settings = await Settings.init({ cwd })
cfgRetryModelFallback.override(settings, false)
cfgRetryUsageAwareFallback.override(settings, false)
const storage = await discoverAuthStorage(undefined, { settings })
try {
	const registry = new ModelRegistry(storage)
	await registry.refresh()
	await loadCliExtensionProviders(registry, settings, cwd)
	// Price and dispatch from the same snapshot. Never run CLI selector
	// expansion: even a fully qualified model can inherit a fallback chain.
	const models = new Map<string, Model>()
	for (const model of registry.getAvailable("chat")) {
		// OMP learns unknown thinking controls with separate, billable
		// completions that never appear in the requested stream's usage.
		if (model.thinking?.unverified || model.thinking?.dialectUnverified) {
			continue
		}
		const pricing = getModelPricingStatus(model)
		if (pricing === "unknown" || pricing === "variable") continue
		models.set(`${model.provider}/${model.id}`, model)
	}
	// The meter enforces individual grants. Use OMP's scoped-client policy
	// as well so sandbox options cannot set upstream headers or billing.
	const clients = new AuthGatewayClientTable(storage.sessions, [])
	const token = crypto.randomUUID()
	clients.set([{ name: "bench", tokenSha256: hashAuthGatewayToken(token) }])
	const client = clients.authenticate(token)
	if (!client) throw new Error("Cannot scope Bench gateway requests")
	const router = createAuthGatewayRouter({
		resolveModel: (id) => models.get(id),
		storage,
	})
	try {
		await serveAuthGatewayStdio({
			input,
			async route(req) {
				if (req.method !== "GET" || new URL(req.url).pathname !== MODELS) {
					return router.route(req, "bench", client)
				}
				// Pi-native omits routing. Only the digest belongs in the plan.
				const bindings: Record<string, string> = {}
				const catalog = []
				for (const [id, model] of models) {
					if (!client.allows(model)) continue
					bindings[id] = fingerprint({
						api: model.api,
						baseUrl: model.baseUrl,
						transport: model.transport,
						requestModelId: model.requestModelId,
						compatConfig: model.compatConfig,
						cost: model.cost,
						maxTokens: model.maxTokens,
					})
					const entry = toPiNativeModelSpec(model)
					// Native Google continuations bill the entire prompt again.
					if (
						(model.api === "google-generative-ai" ||
							model.api === "google-vertex") &&
						typeof model.maxTokens === "number" &&
						model.maxTokens > GOOGLE_SEGMENT
					) {
						entry.maxTokens = GOOGLE_SEGMENT
					}
					catalog.push(entry)
				}
				return Response.json({ models: catalog, bindings })
			},
			write(line) {
				process.stdout.write(line)
			},
		})
	} finally {
		router.close()
		clients.close()
	}
} finally {
	storage.close()
}
