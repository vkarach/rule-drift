"""One self-contained page with the changes of a fix: no network, no scripts."""
import difflib
from html import escape

CSS = """
:root { --bg:#fff; --fg:#1f2328; --dim:#6e7781; --line:#d0d7de; --add:#e6ffec; --addnum:#ccffd8;
        --del:#ffebe9; --delnum:#ffd7d5; --gap:#f6f8fa; --plus:#1a7f37; --minus:#cf222e; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#0d1117; --fg:#e6edf3; --dim:#8b949e; --line:#30363d; --add:#12261e; --addnum:#1b4721;
          --del:#25171c; --delnum:#542426; --gap:#161b22; --plus:#3fb950; --minus:#ff5555; } }
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 16px 48px; background: var(--bg); color: var(--fg);
       font: 14px/1.5 system-ui, sans-serif; }
main { max-width: 1100px; margin: 0 auto; }
h1 { font-size: 16px; font-weight: 600; margin: 0 0 12px; }
ul { list-style: none; padding: 0; margin: 0 0 24px; }
li { padding: 2px 0; }
li a { color: inherit; }
.n { font: 12px ui-monospace, monospace; margin-left: 8px; }
.p { color: var(--plus); } .m { color: var(--minus); }
section { border: 1px solid var(--line); border-radius: 6px; margin-bottom: 20px; overflow: hidden; }
header { padding: 8px 12px; border-bottom: 1px solid var(--line); background: var(--gap);
         font: 13px ui-monospace, monospace; display: flex; justify-content: space-between; gap: 12px; }
.tag { color: var(--dim); }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font: 12.5px/1.6 ui-monospace, SFMono-Regular, Menlo, monospace; }
td { padding: 0 10px; white-space: pre; vertical-align: top; }
td.num { width: 1%; text-align: right; color: var(--dim); user-select: none; padding: 0 8px; }
td.sign { width: 1%; padding: 0 4px; user-select: none; color: var(--dim); }
tr.add td { background: var(--add); } tr.add td.num { background: var(--addnum); }
tr.del td { background: var(--del); } tr.del td.num { background: var(--delnum); }
tr.gap td { background: var(--gap); color: var(--dim); text-align: center; padding: 2px; }
"""


def render(files: dict[str, tuple[str | None, str]], title: str = "Changes") -> str:
    """`files`: path -> (old text or None for a new file, new text)."""
    stats, sections = [], []
    for i, (name, (old, new)) in enumerate(sorted(files.items())):
        rows, plus, minus = _rows((old or "").splitlines(), new.splitlines())
        anchor = f"f{i}"
        tag = "new file" if old is None else ""
        stats.append(f'<li><a href="#{anchor}">{escape(name)}</a><span class="n">'
                     f'<span class="p">+{plus}</span> <span class="m">−{minus}</span></span></li>')
        sections.append(f'<section id="{anchor}"><header><span>{escape(name)}</span><span class="tag">{tag}</span>'
                        f'</header><div class="scroll"><table>{"".join(rows)}</table></div></section>')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)}</title><style>{CSS}</style></head><body><main>'
            f'<h1>{escape(title)}</h1><ul>{"".join(stats)}</ul>{"".join(sections)}</main></body></html>\n')


def _rows(old: list[str], new: list[str], context: int = 3) -> tuple[list[str], int, int]:
    rows, plus, minus = [], 0, 0
    groups = list(difflib.SequenceMatcher(None, old, new, autojunk=False).get_grouped_opcodes(context))
    for g, group in enumerate(groups):
        if g or group[0][1] > 0:
            rows.append('<tr class="gap"><td colspan="4">⋯</td></tr>')
        for op, i1, i2, j1, j2 in group:
            if op == "equal":
                rows += [_row("", i + 1, j + 1, " ", old[i]) for i, j in zip(range(i1, i2), range(j1, j2))]
                continue
            rows += [_row("del", i + 1, "", "−", old[i]) for i in range(i1, i2)]
            rows += [_row("add", "", j + 1, "+", new[j]) for j in range(j1, j2)]
            minus += i2 - i1
            plus += j2 - j1
    if groups and groups[-1][-1][2] < len(old):
        rows.append('<tr class="gap"><td colspan="4">⋯</td></tr>')
    return rows, plus, minus


def _row(kind: str, a, b, sign: str, text: str) -> str:
    return (f'<tr class="{kind}"><td class="num">{a}</td><td class="num">{b}</td>'
            f'<td class="sign">{sign}</td><td>{escape(text)}</td></tr>')


if __name__ == "__main__":  # self-check: python -m ruledrift.fix.html_diff
    page = render({"a.py": ("x = 1\ny = 2\n", "x = 1\ny = 3\n"), "b.py": (None, "<b>\n")})
    assert "+1</span> <span class=\"m\">−1" in page and "new file" in page and "&lt;b&gt;" in page, page
    print("ok")
