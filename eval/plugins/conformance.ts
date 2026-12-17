// Prints the OpenCode plugin's shell decisions and rendered messages for policy_cases.json (read by test_conformance.py).
import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";
const here = fileURLToPath(new URL(".", import.meta.url));
const stub = pathToFileURL(here + "opencode-plugin-stub.ts").href;
registerHooks({ resolve: (spec, ctx, next) => (spec === "@opencode/plugin" ? { url: stub, shortCircuit: true } : next(spec, ctx)) });
const { shellDecision, msg } = await import("./guardrail.ts");
const { prismaPending, prismaRemoved, prismaFieldsRemoved } = await import("./guardrail-core.ts");
const policy = JSON.parse(readFileSync(here + "policy.json", "utf8"));
const cases = JSON.parse(readFileSync(here + "policy_cases.json", "utf8"));
console.log(JSON.stringify({
  shell: cases.shell.map((c: any) => shellDecision(c.command)),
  prisma_pending: (cases.prisma_pending ?? []).map((c: any) => prismaPending(c.out, policy.prisma_pending ?? [])),
  prisma_removed: (cases.prisma_removed ?? []).map((c: any) => prismaRemoved(c.before, c.after)),
  prisma_fields_removed: (cases.prisma_fields_removed ?? []).map((c: any) => prismaFieldsRemoved(c.before, c.after)),
  messages: Object.fromEntries(Object.entries(cases.messages).map(([k, v]) => [k, msg(k, v as any)])),
}));
