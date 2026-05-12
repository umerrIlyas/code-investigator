// Turn raw tool calls into human labels for the UI.
//
// Investigator tools: repo_overview, list_dir, read_file, grep, find_files.
// We keep the labels short enough to fit on one line in the active-step
// indicator. Each label also gets a category we use to pick an icon/color.

export type ToolCategory = "explore" | "read" | "search" | "overview";

export interface ToolLabel {
  verb: string; // present-progressive for the active state, e.g. "Reading"
  target: string; // what we're acting on, e.g. "src/auth.py:1-40"
  category: ToolCategory;
}

export function labelForTool(name: string, input: Record<string, unknown>): ToolLabel {
  switch (name) {
    case "repo_overview":
      return { verb: "Reading repo overview", target: "", category: "overview" };
    case "list_dir": {
      const path = (input.path as string) || ".";
      return { verb: "Listing", target: path === "." ? "/" : path + "/", category: "explore" };
    }
    case "read_file": {
      const path = (input.path as string) || "";
      const start = input.start as number | undefined;
      const end = input.end as number | undefined;
      const range = start ? `:${start}${end ? `-${end}` : ""}` : "";
      return { verb: "Reading", target: `${path}${range}`, category: "read" };
    }
    case "grep": {
      const pat = (input.pattern as string) || "";
      const glob = input.glob as string | undefined;
      const where = glob ? ` in ${glob}` : "";
      return {
        verb: "Searching",
        target: `"${truncate(pat, 50)}"${where}`,
        category: "search",
      };
    }
    case "find_files": {
      const pat = (input.pattern as string) || "";
      return { verb: "Finding files", target: pat, category: "search" };
    }
    default:
      return { verb: name, target: shortJson(input), category: "explore" };
  }
}

function truncate(s: string, n: number): string {
  return s.length <= n ? s : s.slice(0, n - 1) + "…";
}

function shortJson(input: Record<string, unknown>): string {
  try {
    const s = JSON.stringify(input);
    return s.length > 60 ? s.slice(0, 59) + "…" : s;
  } catch {
    return "";
  }
}
