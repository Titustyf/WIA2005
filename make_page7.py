#!/usr/bin/env python3
"""Week 7 assignment: generate your intent-based API sync page from week7/intent.yaml and week7/README.md.

Run it from your netlab folder:
    python3 make_page7.py week7/intent.yaml

It reads week7/intent.yaml, your captured evidence (week7/evidence/), and your design explanation
from week7/README.md, then writes docs/week7/index.html for GitHub Pages.
"""
import datetime
import html
import json
import os
import re
import sys

import yaml

EVIDENCE = [
    ("dry-run", "week7/evidence/dry-run.txt", "Dry run: planning VLAN and ACL changes without modifying the API"),
    ("apply", "week7/evidence/apply.txt", "Initial sync: applying week7/intent.yaml to the API"),
    ("second-run", "week7/evidence/second-run.txt", "Second run: idempotent reconciliation with no duplicate resources"),
    ("expiry", "week7/evidence/expiry.txt", "Token expiry handling: re-authenticating on HTTP 401 and retrying"),
]


def esc(text):
    return html.escape(str(text))


def render_inline_md(text):
    """Escape HTML and render basic inline Markdown (`code` and **bold**)."""
    escaped = esc(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    return escaped


def readme_section(md_path="week7/README.md"):
    """Parse week7/README.md into clean HTML sections, lists, code blocks, and paragraphs."""
    if not os.path.exists(md_path):
        print(f"WARNING: {md_path} not found")
        return f'<p class="missing">Missing: {esc(md_path)}</p>'

    with open(md_path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    out = []
    in_code = False
    code_lines = []
    in_list = False
    para_lines = []

    def flush_para():
        if para_lines:
            out.append(f"<p>{render_inline_md(' '.join(para_lines))}</p>")
            para_lines.clear()

    def close_list():
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    for line in lines:
        stripped = line.strip()

        # Fenced code blocks
        if stripped.startswith("```"):
            flush_para()
            close_list()
            if in_code:
                out.append(f"<pre>{esc(chr(10).join(code_lines))}</pre>")
                code_lines.clear()
                in_code = False
            else:
                in_code = True
            continue

        if in_code:
            code_lines.append(line)
            continue

        # Blank line
        if not stripped:
            flush_para()
            close_list()
            continue

        # Headings (#, ##, ###)
        if stripped.startswith("### "):
            flush_para()
            close_list()
            out.append(f"<h4>{render_inline_md(stripped[4:])}</h4>")
        elif stripped.startswith("## "):
            flush_para()
            close_list()
            out.append(f"<h3>{render_inline_md(stripped[3:])}</h3>")
        elif stripped.startswith("# "):
            flush_para()
            close_list()
            out.append(f"<h3>{render_inline_md(stripped[2:])}</h3>")
        # Numbered questions like "1. How does sync.py..."
        elif re.match(r"^\d+\.\s+", stripped):
            flush_para()
            close_list()
            out.append(f"<h3>{render_inline_md(stripped)}</h3>")
        # Bullet items (- or *)
        elif stripped.startswith("- ") or stripped.startswith("* "):
            flush_para()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{render_inline_md(stripped[2:])}</li>")
        else:
            close_list()
            para_lines.append(stripped)

    flush_para()
    close_list()
    if in_code and code_lines:
        out.append(f"<pre>{esc(chr(10).join(code_lines))}</pre>")

    return "\n".join(out)


def vlans_section(spec):
    vlans = spec.get("vlans", [])
    if not vlans:
        return "<p>No VLANs defined in intent.</p>"
    last4 = str(spec.get("student_id_last4", "4883"))
    octet2 = int(last4[2:])
    rows = ""
    for v in vlans:
        vid = v.get("id", "")
        name = v.get("name", "")
        subnet = v.get("subnet") or f"10.{octet2}.{vid}.0/24"
        rows += f"<tr><td><code>{esc(vid)}</code></td><td>{esc(name)}</td><td><code>{esc(subnet)}</code></td></tr>"
    return (
        "<table><tr><th>VLAN ID</th><th>Name</th><th>Subnet</th></tr>"
        f"{rows}</table>"
    )


def acls_section(spec):
    acls = spec.get("acl", [])
    if not acls:
        return "<p>No ACL entries defined in intent.</p>"
    rows = ""
    for a in acls:
        rows += (
            f"<tr><td><code>{esc(a.get('action', ''))}</code></td>"
            f"<td><code>{esc(a.get('src', ''))}</code></td>"
            f"<td><code>{esc(a.get('dst', ''))}</code></td>"
            f"<td><code>{esc(a.get('protocol', ''))}</code></td>"
            f"<td><code>{esc(a.get('port', 'any'))}</code></td>"
            f"<td>{esc(a.get('description', ''))}</td></tr>"
        )
    return (
        "<table><tr><th>Action</th><th>Source</th><th>Destination</th>"
        f"<th>Protocol</th><th>Port</th><th>Description</th></tr>{rows}</table>"
    )


def evidence_section(ev_id, path, title):
    if os.path.exists(path) and open(path, encoding="utf-8").read().strip():
        body = f'<pre id="evidence-{ev_id}">{esc(open(path, encoding="utf-8").read().rstrip())}</pre>'
    else:
        print(f"WARNING: {path} is missing or empty")
        body = f'<pre id="evidence-{ev_id}" class="missing">Missing: {esc(path)}</pre>'
    return f'<h3>{esc(title)}</h3>\n<p class="file">{esc(path)}</p>\n{body}'


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Intent Sync {last4}: declarative API reconciliation</title>
<style>
  body {{ font-family: system-ui, sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.55; color: #1f2937; }}
  h1 {{ font-size: 1.6rem; margin-bottom: .2rem; }}
  h2 {{ margin-top: 2.2rem; border-bottom: 1px solid #e5e7eb; padding-bottom: .25rem; }}
  h3 {{ margin-top: 1.4rem; color: #111827; }}
  ul {{ padding-left: 1.4rem; margin: .5rem 0 1rem; }}
  li {{ margin-bottom: .35rem; }}
  table {{ border-collapse: collapse; width: 100%; font-size: .92rem; margin-bottom: 1rem; }}
  th, td {{ border-bottom: 1px solid #e5e7eb; padding: .35rem .5rem; text-align: left; }}
  pre {{ background: #111827; color: #f3f4f6; padding: .8rem; border-radius: .4rem; overflow-x: auto; font-size: .82rem; }}
  pre.missing, p.missing {{ background: #fef2f2; color: #991b1b; padding: .5rem .75rem; border-radius: .35rem; }}
  .meta, .file {{ color: #6b7280; font-size: .85rem; }}
  code {{ font-size: .88em; background: #f3f4f6; padding: .1rem .3rem; border-radius: .25rem; }}
  pre code {{ background: none; padding: 0; }}
  .page-navigation {{ display: flex; justify-content: space-between; align-items: center; gap: 1rem; width: 100%; margin-bottom: 1rem; }}
  .page-navigation a:last-child {{ text-align: right; }}
  @media (max-width: 520px) {{ .page-navigation {{ flex-wrap: wrap; }} }}
</style>
</head>
<body>
<div class="page-navigation">
     <a href="../week6/">←Week 6: overlay</a>
     <a href="../week8/">
        Week 8: YANG data modeling→</a>
</div>
<h1>Intent-based network reconciliation, via REST API</h1>
<p class="meta">Student ID ending {last4} · generated from <code>{source}</code> and <code>{readme_path}</code> by <code>make_page7.py</code> on {today}</p>
<p id="summary">Declarative reconciliation of {n_vlans} VLANs and {n_acls} ACL entries on <code>10.{octet2}.0.0/16</code> using idempotent HTTP operations, exponential backoff, and runtime token authentication.</p>

<h2>Desired Intent (<code>{source}</code>)</h2>
<h3>VLANs</h3>
<section id="vlans">{vlans}</section>
<h3>ACL Entries</h3>
<section id="acls">{acls}</section>

<h2>Evidence from <code>sync.py</code> runs</h2>
<section id="evidence">{evidence}</section>

<h2>Design and Implementation Explanation (from <code>{readme_path}</code>)</h2>
<section id="readme-explanation">{readme_html}</section>

<script type="application/json" id="intent-data">{data}</script>
</body>
</html>
"""


def main():
    source = sys.argv[1] if len(sys.argv) >= 2 else "week7/intent.yaml"
    readme_path = sys.argv[2] if len(sys.argv) >= 3 else "week7/README.md"

    with open(source, encoding="utf-8") as f:
        spec = yaml.safe_load(f) or {}

    last4 = str(spec.get("student_id_last4", "4883"))
    octet2 = int(last4[2:])
    vlans = spec.get("vlans", [])
    acls = spec.get("acl", [])

    os.makedirs("docs/week7", exist_ok=True)
    out_path = "docs/week7/index.html"

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(
            PAGE.format(
                last4=esc(last4),
                octet2=octet2,
                source=esc(source),
                readme_path=esc(readme_path),
                today=datetime.date.today().isoformat(),
                n_vlans=len(vlans),
                n_acls=len(acls),
                vlans=vlans_section(spec),
                acls=acls_section(spec),
                evidence="\n".join(evidence_section(*e) for e in EVIDENCE),
                readme_html=readme_section(readme_path),
                data=json.dumps(spec, indent=2).replace("</", "<\\/"),
            )
        )
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()