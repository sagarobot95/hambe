/**
 * Hambe on Pi. Pi supplies the loop, the terminal and read/bash/edit/write; everything that decides what is allowed
 * stays in Hambe's own Python on the host and is reached through pi/bridge.py. When the bridge can't answer, the
 * answer is "no".
 */
import { realpathSync } from "node:fs";
import net from "node:net";
import { homedir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

const PROVIDER = "colibri";
const ASK_FIRST = process.env.HAMBE_PERMISSIONS !== "none";

// ---------- bridge: one connection per Pi process; it outlives /new and /reload, which load this file again ----------

type Reply = Record<string, any>;

class Bridge {
	private n = 0;
	private waiting = new Map<number, { ok: (r: Reply) => void; fail: (e: Error) => void }>();
	private buf = "";
	private dead?: Error;
	private constructor(private sock: net.Socket) {
		sock.setEncoding("utf8");
		sock.on("data", (d: string) => {
			this.buf += d;
			for (let i = this.buf.indexOf("\n"); i >= 0; i = this.buf.indexOf("\n")) {
				const r = JSON.parse(this.buf.slice(0, i)) as Reply;
				this.buf = this.buf.slice(i + 1);
				const w = this.waiting.get(r.id);
				this.waiting.delete(r.id);
				if (r.error) w?.fail(new Error(r.error));
				else w?.ok(r);
			}
		});
		const lost = () => {
			this.dead = new Error("Hambe's bridge is gone; quit and start hambe again");
			for (const w of this.waiting.values()) w.fail(this.dead);
			this.waiting.clear();
		};
		sock.on("close", lost);
		sock.on("error", lost);
	}
	static open(path: string): Promise<Bridge> {
		return new Promise((ok, fail) => {
			const s = net.connect(path);
			s.once("error", fail);
			s.once("connect", () => ok(new Bridge(s)));
		});
	}
	ask(op: string, data: Reply = {}, signal?: AbortSignal): Promise<Reply> {
		if (this.dead) return Promise.reject(this.dead);
		const id = ++this.n;
		return new Promise((ok, fail) => {
			this.waiting.set(id, { ok, fail });
			signal?.addEventListener("abort", () => fail(new Error("Cancelled")), { once: true });
			this.sock.write(`${JSON.stringify({ ...data, id, op })}\n`);
		});
	}
	close() {
		this.sock.end();
	}
}

const shared = globalThis as { __hambeBridge?: Promise<Bridge> };
const bridge = () => (shared.__hambeBridge ??= Bridge.open(process.env.HAMBE_SOCK ?? ""));

// ---------- helpers ----------

/** The real file a path means, following links, as Pi's edit/write will see it (also when it doesn't exist yet). */
function realPath(p: string, cwd: string): string {
	if (p.startsWith("file://")) p = fileURLToPath(p);
	if (p === "~" || p.startsWith("~/")) p = join(homedir(), p.slice(1));
	p = resolve(cwd, p);
	const tail: string[] = [];
	for (;;) {
		try {
			return join(realpathSync(p), ...tail);
		} catch {
			if (dirname(p) === p) return join(p, ...tail);
			tail.unshift(basename(p));
			p = dirname(p);
		}
	}
}

/** Commands that only look at things: one plain command, no shell syntax, no option that writes or runs something. */
const LOOKING = /^(ls|pwd|cat|head|tail|wc|grep|git (status|log|diff|show))(\s|$)/;
const looksOnly = (cmd: string) =>
	LOOKING.test(cmd.trim()) && !/[;&|<>`$(){}\\\n\r]/.test(cmd) && !/\s--?(o|output|ext-diff|textconv)/.test(cmd);

const text = (t: string) => ({ content: [{ type: "text" as const, text: t }], details: undefined });

export default function hambe(pi: ExtensionAPI) {
	const allowAll = { bash: false, files: false };
	let notes: string[] = [];

	const tell = (ctx: ExtensionContext, msg: string, kind: "info" | "warning" | "error" = "info") => {
		if (ctx.hasUI) ctx.ui.notify(msg, kind);
		else console.error(msg);
	};
	const showCloud = (ctx: ExtensionContext, on: boolean) =>
		ctx.ui.setStatus("hambe", on ? "☁ cloud ON for this task (/delulu)" : "⌂ local only");

	/** Zero API cost and local by default: the only model Pi itself may talk to is the one on this machine. */
	const backToLocal = async (ctx: ExtensionContext) => {
		if (ctx.model?.provider === PROVIDER) return true;
		const m = ctx.modelRegistry.getAll().find((x) => x.provider === PROVIDER);
		return m ? await pi.setModel(m) : false;
	};

	pi.on("session_start", async (_e, ctx) => {
		const b = await bridge();
		await b.ask("prompt", { prompt: "" }); // a new conversation never inherits a /delulu
		showCloud(ctx, false);
		for (const t of (await b.ask("tools")).tools as Reply[]) {
			pi.registerTool({
				name: t.name,
				label: t.name,
				description: t.description,
				parameters: Type.Unsafe<Reply>(t.inputSchema),
				async execute(_id, args, signal) {
					const r = await (await bridge()).ask("call", { name: t.name, args }, signal);
					return { ...text(r.text), isError: r.isError };
				},
			});
		}
	});

	pi.on("session_shutdown", async (e) => {
		if (e.reason === "quit") (await bridge().catch(() => undefined))?.close();
	});

	pi.on("model_select", async (e, ctx) => {
		if (e.model.provider === PROVIDER) return;
		tell(ctx, "Hambe talks only to the local model. Claude and Gemini are reached with /delulu.", "warning");
		await backToLocal(ctx);
	});

	// ---------- what the user types ----------

	pi.on("input", async (e, ctx) => {
		if (e.source === "extension") return { action: "continue" };
		try {
			if (!(await backToLocal(ctx))) throw new Error("the local model is not selected");
			const typed = e.text.replace(/^\s*\/hambe:/, "/");
			const delulu = /^\s*\/delulu/.test(typed);
			if (delulu && e.streamingBehavior) {
				// It would also open the cloud for the task that is still running.
				tell(ctx, "Hambe is still working. Send /delulu when it has finished (Esc stops it).", "warning");
				ctx.ui.setEditorText(e.text);
				return { action: "handled" };
			}
			const r = await (await bridge()).ask("prompt", { prompt: typed });
			showCloud(ctx, delulu);
			if (e.streamingBehavior) return { action: "transform", text: `${typed}\n\n${r.text}`, images: e.images };
			notes.push(r.text);
			return { action: "transform", text: typed, images: e.images };
		} catch (err) {
			tell(ctx, `Hambe did not send that: ${(err as Error).message}`, "error");
			return { action: "handled" };
		}
	});

	pi.on("before_agent_start", () => {
		const content = notes.filter(Boolean).join("\n");
		notes = [];
		if (content)
			return { message: { customType: "hambe", content, display: !/^\[hambe\] Cloud delegation is OFF[^\n]*$/.test(content) } };
	});

	// ---------- what the model wants to do ----------

	pi.on("tool_call", async (e, ctx) => {
		const input = e.input as Reply;
		const isBash = e.toolName === "bash";
		if (!isBash && e.toolName !== "edit" && e.toolName !== "write") return;
		const what = isBash ? String(input.command) : realPath(String(input.path), ctx.cwd);
		const g = await (await bridge()).ask("guard", isBash
			? { tool: "Bash", input: { command: what } }
			: { tool: "Write", input: { file_path: what } });
		if (g.block) return { block: true, reason: g.reason || "Blocked by Hambe's guard." };

		const kind = isBash ? "bash" : "files";
		if (!ASK_FIRST || allowAll[kind] || (isBash && looksOnly(what))) return;
		if (!ctx.hasUI)
			return { block: true, reason: "This needs the user's approval, and nobody can answer in this mode. Say what you would do instead." };
		const all = isBash ? "Yes, and all commands until I quit" : "Yes, and all file changes until I quit";
		const shown = what.length > 1500 ? `${what.slice(0, 1500)}\n… (${what.length} characters)` : what;
		const a = await ctx.ui.select(`${isBash ? "Run this command?" : `Let Hambe ${e.toolName} this file?`}\n\n${shown}`, ["Yes", all, "No"]);
		if (a === all) allowAll[kind] = true;
		else if (a !== "Yes") return { block: true, reason: "The user said no. Don't retry it another way; ask what they want instead." };
	});

	pi.registerTool({
		name: "AskUserQuestion",
		label: "Question",
		description:
			"Ask the user up to 4 multiple-choice questions and wait for the answers. They can also type their own answer. " +
			"Only the user answers: never fill in answers yourself.",
		parameters: Type.Object({
			questions: Type.Array(
				Type.Object({
					question: Type.String(),
					header: Type.Optional(Type.String({ description: "very short label" })),
					multiSelect: Type.Optional(Type.Boolean()),
					options: Type.Array(Type.Object({ label: Type.String(), description: Type.Optional(Type.String()) })),
				}),
				{ minItems: 1, maxItems: 4 },
			),
		}),
		executionMode: "sequential",
		async execute(_id, input, signal, _update, ctx) {
			const b = await bridge();
			await b.ask("ask", { input }); // refuses pre-filled answers
			if (!ctx.hasUI) throw new Error("Nobody can answer questions in this mode.");
			const answers: Record<string, string> = {};
			for (const q of input.questions) {
				const rows = q.options.map((o, i) => `${i + 1}. ${o.label}${o.description ? `: ${o.description}` : ""}`);
				const other = `${rows.length + 1}. Other (type it)`;
				let answer: string | undefined;
				if (q.multiSelect) {
					const picked = await ctx.ui.input(`${q.question}\n${rows.join("\n")}`, "numbers, e.g. 1,3, or your own words", { signal });
					answer = picked?.trim().match(/^[\d\s,]+$/)
						? picked.split(/[\s,]+/).map((n) => q.options[Number(n) - 1]?.label).filter(Boolean).join(", ")
						: picked;
				} else {
					const row = await ctx.ui.select(q.question, [...rows, other], { signal });
					answer = row === other ? await ctx.ui.input(q.question, "your answer", { signal }) : q.options[rows.indexOf(row ?? "")]?.label;
				}
				if (!answer?.trim()) return text("The user closed the questions without answering. Nothing was saved. Ask what they want.");
				answers[q.question] = answer.trim();
			}
			const saved = await b.ask("ask", { input, answers });
			return text(`The user answered:\n${Object.entries(answers).map(([q, a]) => `- ${q}\n  -> ${a}`).join("\n")}\n\n${saved.text}`.trim());
		},
	});
}
