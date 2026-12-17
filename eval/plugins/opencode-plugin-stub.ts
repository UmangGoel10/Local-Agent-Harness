// Stand-in for "@opencode/plugin" in plain-Node tests: Plugin.define returns the definition unchanged.
export const Plugin = { define: <T>(definition: T): T => definition };
