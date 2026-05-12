// remark plugin: rewrite `[path:start-end]` citation tokens into markdown link
// nodes with a custom `cite:` URL scheme. The renderer in Message.tsx
// intercepts those links and renders them as citation pill buttons.
//
// Why this approach: react-markdown only renders standard MDAST/HAST node
// types. Inventing a "cite" node type would require its own remark→rehype
// transform AND a custom component override that knows how to handle a
// non-standard HAST tag. Reusing the `link` node is one fewer integration
// surface — we just override `<a>` rendering and check the href.

import type { Plugin } from "unified";
import type { Root, Text } from "mdast";
import { visit } from "unist-util-visit";

// Same shape as the backend parser. One char different here would mean
// citations rendered fine on the server but missed in the UI — keep in sync.
const CITATION_RE = /\[([\w./\-]+):(\d+)(?:-(\d+))?\]/g;

export const remarkCitations: Plugin<[], Root> = () => {
  return (tree) => {
    visit(tree, "text", (node, index, parent) => {
      if (index === undefined || !parent) return;
      // Skip citations that are already inside a link node so we don't
      // double-wrap (visit() on `text` already won't enter inlineCode).
      if (parent.type === "link") return;

      const value = node.value;
      const matches = [...value.matchAll(CITATION_RE)];
      if (matches.length === 0) return;

      const children: any[] = [];
      let lastIdx = 0;
      for (const m of matches) {
        const start = m.index ?? 0;
        if (start > lastIdx) {
          children.push({ type: "text", value: value.slice(lastIdx, start) } as Text);
        }
        const path = m[1];
        const s = m[2];
        const e = m[3];
        const label = e ? `${path}:${s}-${e}` : `${path}:${s}`;
        children.push({
          type: "link",
          url: `cite:${label}`,
          children: [{ type: "text", value: `[${label}]` }],
        });
        lastIdx = start + m[0].length;
      }
      if (lastIdx < value.length) {
        children.push({ type: "text", value: value.slice(lastIdx) } as Text);
      }

      // Replace the original text node with the new children.
      parent.children.splice(index, 1, ...children);
      // Return the next index to visit so we don't re-scan the inserted nodes.
      return index + children.length;
    });
  };
};
