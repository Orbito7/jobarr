// Minimal Markdown for the headless run report: headings (or whole-line bold used as
// a heading), bullet/numbered lists, pipe tables, paragraphs, and inline bold,
// code and links. Builds React elements only, never raw HTML, because the
// report is model output.
import type { ReactNode } from "react";

type Block =
  | { kind: "p"; text: string }
  | { kind: "ul" | "ol"; items: { text: string; depth: number }[] }
  | { kind: "table"; rows: string[][] };

export interface Section {
  title: string | null;
  blocks: Block[];
}

const HEADING = /^#{1,6}\s+(.+?)\s*#*$/;
const BOLD_HEADING = /^\*\*(.+?)\*\*:?$/;
const BULLET = /^(\s*)[-*+]\s+(.*)$/;
const NUMBERED = /^(\s*)\d+[.)]\s+(.*)$/;
const TABLE_RULE = /^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$/;

/** Split a report into titled sections; content before the first heading has no title. */
export function parseSections(md: string): Section[] {
  const sections: Section[] = [{ title: null, blocks: [] }];
  let cur = sections[0];
  let para: string[] = [];

  const flush = () => {
    if (para.length) cur.blocks.push({ kind: "p", text: para.join(" ") });
    para = [];
  };
  const pushItem = (kind: "ul" | "ol", text: string, indent: string) => {
    flush();
    const last = cur.blocks[cur.blocks.length - 1];
    const item = { text, depth: indent.length >= 2 ? 1 : 0 };
    if (last && last.kind === kind) last.items.push(item);
    else cur.blocks.push({ kind, items: [item] });
  };

  for (const raw of md.replace(/\r\n?/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    const t = line.trim();
    const heading = HEADING.exec(t) ?? BOLD_HEADING.exec(t);
    let m: RegExpExecArray | null;
    if (!t) {
      flush();
    } else if (heading) {
      flush();
      cur = { title: heading[1], blocks: [] };
      sections.push(cur);
    } else if ((m = BULLET.exec(line))) {
      pushItem("ul", m[2], m[1]);
    } else if ((m = NUMBERED.exec(line))) {
      pushItem("ol", m[2], m[1]);
    } else if (t.startsWith("|")) {
      flush();
      if (TABLE_RULE.test(t)) continue;
      const cells = t.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const last = cur.blocks[cur.blocks.length - 1];
      if (last && last.kind === "table") last.rows.push(cells);
      else cur.blocks.push({ kind: "table", rows: [cells] });
    } else {
      para.push(t);
    }
  }
  flush();
  return sections.filter((s) => s.title !== null || s.blocks.length > 0);
}

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\(https?:\/\/[^\s)]+\))/g;

function inline(text: string): ReactNode[] {
  return text.split(INLINE).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={i} className="font-semibold text-ink">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code key={i} className="rounded bg-elevated px-1 py-0.5 font-mono text-[12px] text-ink">
          {part.slice(1, -1)}
        </code>
      );
    }
    const link = /^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/.exec(part);
    if (link) {
      return (
        <a key={i} href={link[2]} target="_blank" rel="noopener noreferrer" className="text-accent-ink underline underline-offset-2">
          {link[1]}
        </a>
      );
    }
    return part;
  });
}

export function Blocks({ blocks }: { blocks: Block[] }) {
  return (
    <>
      {blocks.map((b, i) => {
        if (b.kind === "p") {
          return (
            <p key={i} className="text-pretty">
              {inline(b.text)}
            </p>
          );
        }
        if (b.kind === "table") {
          const [head, ...body] = b.rows;
          return (
            <div key={i} className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[13px]">
                <thead>
                  <tr className="border-b border-line">
                    {head.map((c, j) => (
                      <th key={j} className="px-2 py-1.5 font-semibold text-ink">
                        {inline(c)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {body.map((r, j) => (
                    <tr key={j} className="border-b border-line-soft align-top">
                      {r.map((c, k) => (
                        <td key={k} className="px-2 py-1.5">
                          {inline(c)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        const List = b.kind === "ul" ? "ul" : "ol";
        return (
          <List
            key={i}
            className={"flex flex-col gap-1.5 pl-5 " + (b.kind === "ul" ? "list-disc" : "list-decimal")}
          >
            {b.items.map((it, j) => (
              <li key={j} className={"text-pretty marker:text-faint " + (it.depth ? "ml-4" : "")}>
                {inline(it.text)}
              </li>
            ))}
          </List>
        );
      })}
    </>
  );
}
