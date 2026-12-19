import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	mkdirSync,
	mkdtempSync,
	rmSync,
	symlinkSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join, resolve } from "node:path"
import process from "node:process"
import { fileURLToPath } from "node:url"

import type { Entry } from "./audit.ts"

const script = fileURLToPath(new URL("audit.ts", import.meta.url))
let agent: string, home: string, project: string, root: string

beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "guidance-audit-"))
	project = join(root, "project")
	home = join(root, "home")
	agent = join(home, "agent")
	mkdirSync(project)
	mkdirSync(home)
})

afterEach(() => {
	rmSync(root, { recursive: true, force: true })
})

const put = (path: string, text: string): void => {
	const target = resolve(project, path)
	mkdirSync(dirname(target), { recursive: true })
	writeFileSync(target, text)
}

const run = (
	...args: string[]
): { status: number | null; stdout: string; stderr: string } => {
	const result = Bun.spawnSync(
		[
			process.execPath,
			"--no-install",
			"--no-env-file",
			"--config=/dev/null",
			script,
			...args,
		],
		{
			cwd: project,
			env: { HOME: home, PI_CODING_AGENT_DIR: agent },
		},
	)
	return {
		status: result.exitCode,
		stdout: result.stdout.toString(),
		stderr: result.stderr.toString(),
	}
}

type Lead = Entry["leads"][number]
const isLead = (value: unknown): value is Lead =>
	typeof value === "object" &&
	value !== null &&
	"line" in value &&
	typeof value.line === "number" &&
	"text" in value &&
	typeof value.text === "string" &&
	(!("target" in value) || typeof value.target === "string") &&
	"kind" in value &&
	(value.kind === "dangling-path" ||
		value.kind === "dangling-anchor" ||
		value.kind === "dangling-uri" ||
		value.kind === "skill-layout" ||
		value.kind === "skill-structure" ||
		value.kind === "skill-root-file")

const isEntry = (value: unknown): value is Entry =>
	typeof value === "object" &&
	value !== null &&
	"path" in value &&
	typeof value.path === "string" &&
	"leads" in value &&
	Array.isArray(value.leads) &&
	value.leads.every(isLead) &&
	(!("size" in value) ||
		(typeof value.size === "object" &&
			value.size !== null &&
			"lines" in value.size &&
			typeof value.size.lines === "number" &&
			"bytes" in value.size &&
			typeof value.size.bytes === "number"))

const report = (...args: string[]): Record<string, Entry> => {
	const result = run("--json", ...args)
	expect(result.status, result.stderr).toBe(0)

	const data: unknown = JSON.parse(result.stdout)
	if (
		typeof data !== "object" ||
		data === null ||
		!("files" in data) ||
		!Array.isArray(data.files) ||
		!data.files.every(isEntry)
	) {
		throw new Error(`Invalid audit report: ${result.stdout}`)
	}
	return Object.fromEntries(data.files.map((entry) => [entry.path, entry]))
}

const fileEntry = (
	files: Record<string, Entry>,
	filename = "AGENTS.md",
): Entry => {
	const entry = files[filename]
	if (!entry) throw new Error(`Audit did not report ${filename}`)
	return entry
}

const leads = (kind: Lead["kind"], filename = "AGENTS.md"): Lead[] =>
	fileEntry(report(), filename).leads.filter((lead) => lead.kind === kind)

const gitHead = "ref: refs/heads/main\n"
const local = "---\ndescription: Check\n---\n# Local\n"
const installed = "---\nname: installed\ndescription: Check\n---\nInstalled.\n"

test("provider precedence and activation flags apply to repeated file selections", () => {
	put(
		"AGENTS.md",
		"rule://check#native rule://off skill://check#local skill://codex/check#other skill://hidden\n",
	)
	put(
		".omp/rules/check.mdc",
		"---\nalwaysApply: true\nquestion: ask\n---\n# Native\n",
	)
	put(".agents/rules/check.md", "---\nalwaysApply: true\n---\n# Fallback\n")
	put(".agent/rules/off.md", "---\nenabled: false\n---\n# Disabled\n")
	put("skills/check/SKILL.md", local)
	put(".codex/skills/check/SKILL.md", "# Other\n")
	put(
		".opencode/skills/hidden/SKILL.md",
		"---\nenabled: false\n---\n# Hidden\n",
	)
	const files = report(
		"--files=./AGENTS.md",
		"--files",
		".omp/rules/check.mdc",
		".agents/rules/check.md",
	)
	expect(fileEntry(files).leads.map((lead) => lead.target)).toStrictEqual([
		"rule://off",
		"skill://hidden",
	])
	expect(fileEntry(files, ".omp/rules/check.mdc").size).toBeUndefined()
	expect(fileEntry(files, ".agents/rules/check.md").size).toBeUndefined()
})

test("sizes respect context depth, precedence and sticky rules", () => {
	put(".git/HEAD", gitHead)
	put("AGENTS.md", "# Café\r\n\r\nLast line")
	put("packages/tool/AGENTS.md", "Shadowed by Claude at this depth.\n")
	put("packages/tool/.claude/CLAUDE.md", "# Local notes\n")
	put("packages/tool/.omp/RULES.md", "Sticky.\n")
	put(
		"packages/tool/.omp/rules/everywhere.md",
		"---\nalwaysApply: true # sticky\n---\nAlways.\n",
	)
	put(
		"packages/tool/.omp/rules/scoped.md",
		"---\nalwaysApply: 'true'\n---\nScoped.\n",
	)
	put(
		"packages/tool/.omp/rules/disabled.md",
		"---\nalwaysApply: true\nenabled: false\n---\nDisabled.\n",
	)
	put("packages/other/AGENTS.md", "Not on the path.\n")
	put(".omp/RULES.md", "Does not fall back.\n")
	put(
		"packages/tool/.omp/rules/triggered.md",
		"---\nalwaysApply: true\ncondition:\n  - rollback\n---\nTriggered instead.\n",
	)
	const files = Object.values(report("--root", "packages/tool"))
	expect(
		Object.fromEntries(
			files.filter((file) => file.size).map((file) => [file.path, file.size]),
		),
	).toStrictEqual({
		"AGENTS.md": { lines: 3, bytes: 20 },
		"packages/tool/.claude/CLAUDE.md": { lines: 1, bytes: 14 },
		"packages/tool/.omp/RULES.md": { lines: 1, bytes: 8 },
		"packages/tool/.omp/rules/everywhere.md": { lines: 4, bytes: 43 },
	})
})

test("nested root uses nearest nonempty native rules and skills", () => {
	put(".git/HEAD", gitHead)
	put(".omp/rules/check.md", "---\nalwaysApply: true\n---\nCheck.\n")
	put(".omp/skills/demo/SKILL.md", "---\ndescription: Check\n---\nDemo.\n")
	put("pkg/AGENTS.md", "See rule://check and skill://demo.\n")
	mkdirSync(join(project, "pkg/.omp"))
	const files = report("--root", "pkg")
	expect(fileEntry(files, "pkg/AGENTS.md").leads).toStrictEqual([])
	expect(fileEntry(files, ".omp/rules/check.md").size).toBeDefined()
	put("pkg/.omp/RULES.md", "Local\n")
	const nested = report("--root", "pkg")
	expect(nested[".omp/rules/check.md"]).toBeUndefined()
	expect(
		fileEntry(nested, "pkg/AGENTS.md").leads.map((lead) => lead.target),
	).toStrictEqual(["rule://check", "skill://demo"])
})

test("a shallower import restores remaining depth", () => {
	put("AGENTS.md", "@1.md @shared.md\n")
	for (let index = 1; index < 4; index++) {
		put(`${index}.md`, `@${index + 1}.md\n`)
	}
	put("4.md", "@shared.md\n")
	put("shared.md", "@leaf.md\n")
	put("leaf.md", "Read this.\n")
	expect(fileEntry(report(), "leaf.md").size).toBeDefined()
})

test("native context takes precedence and sizes include configured extras and imports", () => {
	put(".omp/config.yml", "contextFiles:\n  extra:\n    - TEAM.md\n")
	put(".omp/AGENTS.md", "Read @../decisions.md.\n")
	put(".agent/AGENTS.md", "Shadowed by native.\n")
	put("TEAM.md", "Team notes.\n")
	put("decisions.md", "See `./retired-tool`.\n")
	put("project-notes.md", "Not configured.\n")
	const files = report()
	expect(
		Object.values(files)
			.filter((entry) => entry.size)
			.map((entry) => entry.path),
	).toStrictEqual([".omp/AGENTS.md", "TEAM.md", "decisions.md"])
	expect(fileEntry(files, "decisions.md").leads).toStrictEqual([
		{
			line: 1,
			kind: "dangling-path",
			target: "./retired-tool",
			text: "See `./retired-tool`.",
		},
	])
})

test("missing imports are relative to each context source even in cycles", () => {
	put(".omp/config.yml", "contextFiles:\n  extra: [TEAM.md]\n")
	put(
		".omp/AGENTS.md",
		"Read @../notes/plan.md, then @../missing.md.\n@./local and\t@policy.md!\n",
	)
	put("TEAM.md", "@notes/plan.md @notes/stale.txt @notes/README\n")
	put("notes/plan.md", "@../TEAM.md\nRead @policy.md.\n")
	put("policy.md", "Wrong directory for both imports.\n")
	expect(
		Object.values(report()).flatMap((file) =>
			file.leads
				.filter((lead) => lead.kind === "dangling-path")
				.map((lead) => [file.path, lead.line, lead.target]),
		),
	).toStrictEqual([
		[".omp/AGENTS.md", 1, "../missing.md"],
		[".omp/AGENTS.md", 2, "./local"],
		[".omp/AGENTS.md", 2, "policy.md"],
		["TEAM.md", 1, "notes/stale.txt"],
		["TEAM.md", 1, "notes/README"],
		["notes/plan.md", 2, "policy.md"],
	])
})

test("imports skip code, mentions, globs and non-context guidance", () => {
	put(
		"CLAUDE.md",
		[
			"Ask @alex or @org/team. Mail user@example.md or git@host:org/repo.md.",
			"Example: `see @hidden.md` or ``use `x` and @hidden.md``.",
			"`prefix`@hidden.md @<name>.md @docs/*.md @~not-a-user/path",
			"~~~md\n@hidden.md\n~~~",
			"@empty.md\n",
		].join("\n"),
	)
	put("hidden.md", "Not imported.\n")
	put("empty.md", "")
	put(".omp/RULES.md", "Read @missing.md.\n")
	put(
		"skills/read/SKILL.md",
		"---\nname: read\ndescription: Read files\n---\nRead @missing.md.\n",
	)
	const files = report()
	expect(Object.keys(files)).toStrictEqual([".omp/RULES.md", "CLAUDE.md"])
	expect(fileEntry(files, "CLAUDE.md").leads).toStrictEqual([])
	expect(fileEntry(files, ".omp/RULES.md").leads).toStrictEqual([])
})

test("imports stop at five hops and stay inside the workspace", () => {
	put(
		"AGENTS.md",
		`@${project}/1.md @../outside.md @other/outside.md @other/missing.md\n`,
	)
	for (let index = 1; index < 5; index++) {
		put(`${index}.md`, `@${index + 1}.md\n`)
	}
	put("5.md", "@6.md\n")
	put("6.md", "Too deep\n")
	put("../outside.md", "Outside\n")
	symlinkSync(root, join(project, "other"))
	const files = report()
	expect(fileEntry(files, "5.md").size).toBeDefined()
	expect(files["6.md"]).toBeUndefined()
	expect(files[join(root, "outside.md")]).toBeUndefined()
	expect(fileEntry(files, "5.md").leads).toStrictEqual([])
	expect(fileEntry(files).leads).toStrictEqual([])
})

test("context above the checkout stops short of home, but explicit home imports work", () => {
	put(join(home, "AGENTS.md"), "Skip home\n")
	put(join(home, "team/AGENTS.md"), "Read @~/shared.md.\n")
	put(join(home, "shared.md"), "Shared\n")
	put(join(home, "team/proj/.git/HEAD"), gitHead)
	put(join(home, "team/proj/AGENTS.md"), "Local\n")
	const files = report("--root=~/team/proj")
	expect(Object.keys(files)).toStrictEqual([
		join(home, "shared.md"),
		join(home, "team/AGENTS.md"),
		"AGENTS.md",
	])
})

test("anchors and prose use the target heading, ignoring fenced code and inline examples", () => {
	put(
		"AGENTS.md",
		[
			"## Live section",
			"[Here](#live-section) and [gone](#gone).",
			"Read the Removed topic section of `AGENTS.md`.",
			"Read the Live section section of AGENTS.md.",
			"[Existing](docs/policy.md#linked-title) [gone](docs/policy.md#live-section).",
			"[Custom](docs/policy.md#custom) [second heading](docs/policy.md#repeat-1).",
			"[Web](https://example.test/doc#unchecked)",
			"Example: `[not a link](#ignored)`.",
			"```md\n## Gone\n```\n",
		].join("\n"),
	)
	put(
		"docs/policy.md",
		'[Linked](elsewhere.md) title\n============================\n\n## Repeat\n## Repeat\n<a id="custom"></a>\n',
	)
	expect(
		leads("dangling-anchor").map((lead) => [lead.line, lead.target]),
	).toStrictEqual([
		[2, "#gone"],
		[3, "AGENTS.md#removed-topic"],
		[5, "docs/policy.md#live-section"],
	])
})

test("reference definitions handle encoded local names, fragments and Unicode headings", () => {
	put(
		"AGENTS.md",
		"\uFEFF# Straße\n[one]: <#strasse>\n[two]: <guide%20one.md#caf%C3%A9>\n[three]: guide%20one.md#old\n[four]: <missing.md>\n",
	)
	put("guide one.md", "## Café\n")
	expect(
		fileEntry(report()).leads.map((lead) => [
			lead.line,
			lead.kind,
			lead.target,
		]),
	).toStrictEqual([
		[4, "dangling-anchor", "guide%20one.md#old"],
		[5, "dangling-path", "missing.md"],
	])
})

test("selected file resolves source names and wrapped headings", () => {
	put("src/helper.ts", "export {}\n")
	put("guide.markdown", "# Setup\n")
	put(
		"AGENTS.md",
		"Use `helper.ts` or `missing.ts`.\nRead THE Setup section of guide.markdown.\nRead THE Removed\nheading of guide.markdown.\n",
	)
	const files = report("--files", "AGENTS.md")
	expect(
		fileEntry(files).leads.map((lead) => [lead.line, lead.target]),
	).toStrictEqual([
		[1, "missing.ts"],
		[3, "guide.markdown#removed"],
	])
})

test("root-relative Markdown links start at checkout, not cwd", () => {
	put(".git/HEAD", gitHead)
	put("docs/guide.md", "# Install\n")
	put(
		"pkg/AGENTS.md",
		"[ok](/docs/guide.md#install) [bad](/docs/guide.md#gone)\n[missing](/docs/missing.md) [not repo](//example.test/guide.md)\n[sibling](docs/guide.md) [normal](../docs/guide.md#install)\n",
	)
	const files = report("--root", "pkg")
	expect(
		fileEntry(files, "pkg/AGENTS.md").leads.map((lead) => lead.target),
	).toStrictEqual(["/docs/guide.md#gone", "/docs/missing.md", "docs/guide.md"])
})

test("plugin metadata beside a skill does not hide valid or stale links", () => {
	const skills = join(home, ".omp/plugins/node_modules/@scope/plugin/skills")
	put(join(skills, "plugin.json"), "{}")
	put(join(skills, "installed/SKILL.md"), installed)
	put("AGENTS.md", "See `skill://installed` and [gone](/README.md/gone.md).\n")
	put("README.md", "# Read me\n")
	expect(fileEntry(report()).leads.map((lead) => lead.target)).toStrictEqual([
		"/README.md/gone.md",
	])
})

test("guidance URIs skip placeholders and resolve local and installed names", () => {
	put(
		"AGENTS.md",
		[
			"See `rule://checkout`, `skill://verify/setup.md`, and `skill://installed`.",
			"See `rule://retired`, `skill://missing` and `skill://verify/gone.md`.",
			"Read `rule://<name>` and `skill://<name>` to see the syntax.",
			"Example: `skill://namespace/<name>/SKILL.md`.\n",
		].join("\n"),
	)
	put(
		".omp/rules/checkout.md",
		"---\ndescription: Checkout\n---\nCheckout behavior.\n",
	)
	put("skills/verify/SKILL.md", "---\ndescription: Verify\n---\nSkill body.\n")
	put("skills/verify/setup.md", "## Setup\n")
	put(join(agent, "skills/installed/SKILL.md"), installed)
	expect(
		leads("dangling-uri").map((lead) => [lead.line, lead.target]),
	).toStrictEqual([
		[2, "rule://retired"],
		[2, "skill://missing"],
		[2, "skill://verify/gone.md"],
	])
})

test("namespaced skills own their resources before bare skill paths", () => {
	put("skills/verify/SKILL.md", "---\ndescription: Verify\n---\n# Local\n")
	put("skills/tools/SKILL.md", "---\ndescription: Tools\n---\n# Bare\n")
	put("skills/tools/verify/references/wrong.md", "# Decoy\n")
	put("skills/tools/references/guide.md", "# Guide\n")
	const plugin = join(home, ".omp/plugins/node_modules/tools/skills/verify")
	put(join(plugin, "SKILL.md"), "---\ndescription: Verify\n---\n# Plugin\n")
	put(join(plugin, "references/setup guide.md"), "# Install\n")
	put(
		"AGENTS.md",
		[
			"[local](skill://verify#local) [plugin](skill://tools/verify#plugin)",
			"Read skill://tools/verify/references/setup%20guide.md#install.",
			"Read skill://tools/references/guide.md#guide.",
			"Read skill://tools/verify/references/wrong.md.",
			"Read skill://tools/verify#local.",
			"Read skill://tools/verify/references/setup%20guide.md#gone.\n",
		].join("\n"),
	)
	expect(
		fileEntry(report()).leads.map((lead) => [lead.line, lead.kind]),
	).toStrictEqual([
		[4, "dangling-uri"],
		[5, "dangling-anchor"],
		[6, "dangling-anchor"],
	])
})

test("only discoverable skills claim names and normalized aliases", () => {
	const plugins = join(home, ".omp/plugins/node_modules")
	put("skills/check/SKILL.md", local)
	put("skills/invalid/SKILL.md", "# No description\n")
	put(".omp/skills/check/SKILL.md", "# No description\n")
	put(join(plugins, "lint-rules/skills/check/SKILL.md"), "# Missing\n")
	put(
		join(plugins, "lint.rules/skills/check/SKILL.md"),
		"---\ndescription: Check lint\n---\n# Plugin\n",
	)
	put(
		"AGENTS.md",
		"skill://lint-rules/check#plugin skill://lint.rules/check\nskill://native/check skill://invalid skill://lint-rules/check~2\n",
	)
	expect(fileEntry(report()).leads.map((lead) => lead.target)).toStrictEqual([
		"skill://lint.rules/check",
		"skill://native/check",
		"skill://invalid",
		"skill://lint-rules/check~2",
	])
})

test("collision aliases exclude duplicates and invalid raw names", () => {
	put("skills/check/SKILL.md", local)
	put(".agent/skills/check/SKILL.md", "# Other\n")
	put(".agents/skills/check/SKILL.md", "# Third\n")
	put(".claude/skills/check/SKILL.md", local)
	put(".claude/skills/unique/SKILL.md", "# Unique\n")
	put(
		"skills/fake/SKILL.md",
		"---\nname: bogus/check\ndescription: Check\n---\n# Fake\n",
	)
	put(
		"AGENTS.md",
		"skill://agents/check#other skill://agents/check~2#third\nskill://claude/check skill://claude/unique skill://bogus/check\n",
	)
	expect(fileEntry(report()).leads.map((lead) => lead.target)).toStrictEqual([
		"skill://claude/check",
		"skill://claude/unique",
		"skill://bogus/check",
	])
})

test("skill resource paths reject traversal even when the target exists", () => {
	put("skills/check/SKILL.md", local)
	put("skills/check/references/setup.md", "# Setup\n")
	put(
		"skills/elsewhere/SKILL.md",
		"---\ndescription: Elsewhere\n---\n# Other\n",
	)
	symlinkSync("../elsewhere", join(project, "skills/check/link"))
	const invalid = [
		"skill://check/references/../SKILL.md",
		"skill://check/%2e%2e/check/SKILL.md",
		"skill://check/%2FSKILL.md",
		"skill://check/%00",
		"skill://check/link/SKILL.md",
	]
	put("AGENTS.md", [...invalid, "skill://check/references"].join("\n"))
	expect(leads("dangling-uri").map((lead) => lead.target)).toStrictEqual(
		invalid,
	)
})

test("checkout guidance checks local rules, skills and bench references", () => {
	put("omp/rules/check.md", "# Local\n")
	put(join(agent, "rules/check.md"), "# Installed\n")
	put("skills/check/SKILL.md", local)
	const paths = [
		"omp/agents/reviewer.md",
		"omp/commands/review.md",
		"omp/extensions/review.md",
		"omp/rules/review.md",
		"omp/RULES.md",
		"omp/WATCHDOG.md",
		"bench/references/cases.md",
	]
	for (const path of paths) {
		put(
			path,
			"See rule://check#local, skill://check#local and skill://retired.\nInspect `package.json` and `.omp/rules/` in the user's project.\n",
		)
	}
	const files = report()
	paths.sort()
	expect(Object.keys(files)).toStrictEqual(paths)
	for (const path of paths) {
		expect(
			fileEntry(files, path).leads.map((lead) => lead.target),
		).toStrictEqual(["skill://retired"])
	}
})

test("skill structure reports unusable or misplaced bundles", () => {
	for (const [path, content] of Object.entries({
		empty: "",
		blank: "---\ndescription: ''\n---\nCheck\n",
		unclosed: "---\nname: unclosed\ndescription: Check\n",
		mismatch: "---\nname: another\ndescription: Check\n---\nCheck\n",
		body: "---\nname: body\ndescription: Check\n---\n \n",
		"nested/check": "---\nname: check\ndescription: Check\n---\nCheck\n",
		manual:
			"---\nname: manual\ndescription: >-\n  Check\nhide: true\n---\nCheck\n",
		disabled: "---\nenabled: false\n---\n",
	})) {
		put(`skills/${path}/SKILL.md`, content)
	}
	const files = report()
	expect(Object.keys(files)).toStrictEqual([
		"skills/blank/SKILL.md",
		"skills/body/SKILL.md",
		"skills/empty/SKILL.md",
		"skills/mismatch/SKILL.md",
		"skills/nested/check/SKILL.md",
		"skills/unclosed/SKILL.md",
	])
	expect(
		fileEntry(files, "skills/nested/check/SKILL.md").leads[0],
	).toMatchObject({
		kind: "skill-layout",
		line: 0,
	})
	expect(fileEntry(files, "skills/mismatch/SKILL.md").leads[0]).toMatchObject({
		kind: "skill-structure",
		line: 1,
		text: "name differs from directory",
	})
})

test("portable skills check bundled resources but not consumer filenames", () => {
	put(
		"skills/check/SKILL.md",
		[
			"---\nname: check\ndescription: Check\n---",
			"Inspect `playwright.config.ts` in the user's project.",
			"Run [helper](scripts/check.ts) or [missing](scripts/retired.ts).",
			"Use [data](assets/test%20data.json) and `assets/missing.json`.\n",
		].join("\n"),
	)
	put("skills/check/scripts/check.ts", "export {}\n")
	put("skills/check/assets/test data.json", "{}\n")
	expect(
		leads("dangling-path", "skills/check/SKILL.md").map((lead) => lead.target),
	).toStrictEqual(["scripts/retired.ts", "assets/missing.json"])
})

test("null and empty block descriptions do not claim skill names", () => {
	put("AGENTS.md", "skill://blank skill://block skill://real skill://quoted\n")
	for (const [name, description] of Object.entries({
		blank: "null",
		block: ">-",
		real: "|-\n  Use when asked # including this detail",
		quoted: "' # title' # comment",
	})) {
		put(
			`skills/${name}/SKILL.md`,
			`---\nname: ${name}\ndescription: ${description}\n---\nRun\n`,
		)
	}
	expect(leads("dangling-uri").map((lead) => lead.target)).toStrictEqual([
		"skill://blank",
		"skill://block",
	])
})

test("audit skips eval batches and skill fixture guidance", () => {
	put("skills/check/SKILL.md", local)
	put("skills/check/tests/fixtures/AGENTS.md", "skill://fixture\n")
	put(".omp/evals/check/confirm-1/base/AGENTS.md", "skill://batch\n")
	put(".omp/evals/check/confirm-1/.omp/skills/test/SKILL.md", "skill://test\n")
	expect(report()).toStrictEqual({})
})

test("skill root holds only SKILL.md and folders", () => {
	put("skills/verify/SKILL.md", "---\nname: verify\n---\nSkill body.\n")
	put("skills/verify/notes.md", "## Notes\n")
	put("skills/verify/run.ts", "export {}\n")
	put("skills/verify/references/setup.md", "## Setup\n")
	const flagged = Object.values(report()).filter((file) =>
		file.leads.some((lead) => lead.kind === "skill-root-file"),
	)
	expect(flagged.map((file) => file.path)).toStrictEqual([
		"skills/verify/notes.md",
		"skills/verify/run.ts",
	])
})

test("skill reference links resolve from the linking file", () => {
	put(
		"skills/verify/SKILL.md",
		"---\nname: verify\n---\nRead [setup](references/setup.md).\n",
	)
	put(
		"skills/verify/references/setup.md",
		"See [SKILL.md](../SKILL.md) and [SKILL.md](SKILL.md).\n",
	)
	const all = Object.values(report()).flatMap((entry) => entry.leads)
	expect(
		all
			.filter((lead) => lead.kind === "dangling-path")
			.map((lead) => lead.target),
	).toStrictEqual(["SKILL.md"])
})

test("empty agent dir means the default one", () => {
	agent = ""
	put("AGENTS.md", "See `skill://installed`.\n")
	put(join(home, ".omp/agent/skills/installed/SKILL.md"), installed)
	expect(fileEntry(report()).leads).toStrictEqual([])
})

test("backticked repo paths ignore routes, globs and commands", () => {
	put(
		"AGENTS.md",
		[
			"Read `src/stale.rs` and `src/valid.rs:4`.",
			"Read `.omp/gone.md` instead.",
			"Call `/api/orders`, `cargo run`, `src/*.rs` or `record.field`.",
			"Do not edit `../other-repo/private.md`.\n",
		].join("\n"),
	)
	put("src/valid.rs", "")
	expect(
		leads("dangling-path").map((lead) => [lead.line, lead.target]),
	).toStrictEqual([
		[1, "src/stale.rs"],
		[2, ".omp/gone.md"],
	])
})

test("selected files keep clean results and use the full catalog", () => {
	put(".git/HEAD", gitHead)
	put("pkg/AGENTS.md", "See skill://check and @missing.md.\n")
	put("skills/check/SKILL.md", "---\ndescription: Check\n---\n# Usage\n")
	const clean = "omp/commands/check.md"
	put(clean, "See skill://check#usage.\n")
	put("omp/commands/other.md", "See skill://check#removed.\n")
	const args = ["--root", "pkg", "--files", clean, "pkg/AGENTS.md"]
	const files = report(...args)
	expect(Object.keys(files)).toStrictEqual([clean, "pkg/AGENTS.md"])
	expect(fileEntry(files, clean).leads).toStrictEqual([])
	expect(
		fileEntry(files, "pkg/AGENTS.md").leads.map((lead) => lead.target),
	).toStrictEqual(["missing.md"])
	expect(fileEntry(files, "pkg/AGENTS.md").size).toBeDefined()
	const result = run(...args)
	expect(result.status, result.stderr).toBe(0)
	expect(result.stdout).toContain(`${clean} (no leads)`)
	expect(result.stdout).toContain("1 [dangling-path]")
	expect(result.stdout).not.toContain("other.md")
	const full = report("--root", "pkg")
	expect(full[clean]).toBeUndefined()
	expect(
		fileEntry(full, "omp/commands/other.md").leads.map((lead) => lead.target),
	).toStrictEqual(["skill://check#removed"])
})

test("unscanned targets fail without partial output", () => {
	put("AGENTS.md", "Check.\n")
	put("notes.md", "Not guidance.\n")
	put("fixtures/AGENTS.md", "Skipped.\n")
	for (const path of [
		"missing.md",
		"notes.md",
		"fixtures/AGENTS.md",
		"fixtures",
		"../AGENTS.md",
		"pkg/../AGENTS.md",
		join(project, "AGENTS.md"),
	]) {
		const result = run("--json", "--files", "AGENTS.md", path)
		expect(result.status).toBe(2)
		expect(result.stderr).toContain(path)
		expect(result.stdout).toBe("")
	}
	for (const args of [
		["--files"],
		["--root"],
		["--files", "--json"],
		["--invalid"],
	]) {
		expect(run(...args).status).toBe(2)
	}
})

test("unscanned files report checkout root, not session directory", () => {
	put(".git/HEAD", gitHead)
	put("pkg/AGENTS.md", "Check.\n")
	put("docs/setup.md", "Setup.\n")
	put(".omp/WATCHDOG.yml", "enabled: true\n")
	const args = [
		"--root",
		"pkg",
		"--files",
		"pkg/AGENTS.md",
		"missing.md",
		"docs/setup.md",
		".omp/WATCHDOG.yml",
	]
	for (const flags of [[], ["--json"]]) {
		const result = run(...flags, ...args)
		expect(result.status).toBe(2)
		expect(result.stdout).toBe("")
		expect(result.stderr).toContain(`Audit root: ${project}\n`)
		expect(result.stderr).toContain(
			"not scanned: .omp/WATCHDOG.yml, docs/setup.md, missing.md",
		)
		expect(result.stderr).not.toContain("pkg/AGENTS.md")
	}
})

test("selected skill layout leads are not lost", () => {
	put("skills/check/SKILL.md", local)
	const path = "skills/check/stray.ts"
	put(path, "export {}\n")
	expect(
		fileEntry(report("--files", path), path).leads.map((lead) => lead.kind),
	).toStrictEqual(["skill-root-file"])
})

test("text groups results and nonexistent root is an error", () => {
	put("AGENTS.md", "Read `docs/gone.md`.\n")
	put(".omp/RULES.md", "For now this holds.\n")
	const result = run()
	expect(result.status, result.stderr).toBe(0)
	expect(result.stdout).toContain("AGENTS.md (1 lines, 21 bytes)")
	expect(result.stdout).toContain(".omp/RULES.md (1 lines, 20 bytes)")
	expect(result.stdout).toContain(
		"1 [dangling-path] Read `docs/gone.md`. → docs/gone.md",
	)
	expect(run("--root", "does-not-exist").status).toBe(2)
})
