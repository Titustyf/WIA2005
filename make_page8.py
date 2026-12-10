#!/usr/bin/env python3
"""Week 8 assignment: generate your YANG validation & intent-gate page from week8/ artifacts.

Run it from your netlab folder:
    python3 make_page8.py week8/intent.yaml

It reads week8/intent.yaml, week8/wic2005-intent.yang, week8/tests/, your captured evidence
(week8/evidence/), and your design explanation from week8/README.md, then writes
docs/week8/index.html for GitHub Pages.
"""
import datetime
import glob
import html
import json
import os
import re
import sys

import yaml

EVIDENCE = [
    ("tests", "week8/evidence/tests.txt", "Validation test suite: positive and negative YANG fixture checks"),
    ("gate", "week8/evidence/gate.txt", "Validation gate: rejecting invalid intent before API reconciliation"),
    ("update", "week8/evidence/update.txt", "Validated update: reconciling intent after passing schema validation"),
]


def esc(text):
    return html.escape(str(text))


def render_inline_md(text):
    """Escape HTML and render basic inline Markdown (`code` and **bold**)."""
    escaped = esc(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    return escaped


def readme_section(md_path="week8/README.md"):
    """Parse week8/README.md into clean HTML sections, lists, code blocks, and paragraphs."""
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

        if not stripped:
            flush_para()
            close_list()
            continue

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
        elif re.match(r"^\d+\.\s+", stripped):
            flush_para()
            close_list()
            out.append(f"<h3>{render_inline_md(stripped)}</h3>")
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


def extract_intent(spec):
    """Support both flat intent YAML and a single YANG root container."""
    if not isinstance(spec, dict):
        return {}
    if "vlans" in spec or "acl" in spec or "acls" in spec:
        return spec
    for val in spec.values():
        if isinstance(val, dict) and ("vlans" in val or "acl" in val or "acls" in val):
            return val
    return spec


def vlans_section(spec):
    vlans = spec.get("vlans", [])
    if not vlans:
        return "<p>No VLANs defined in intent.</p>"
    last4 = str(spec.get("student_id_last4", "4883"))
    octet2 = int(last4[2:]) if len(last4) >= 4 and last4[2:].isdigit() else 83
    rows = ""
    for v in vlans:
        vid = v.get("id", "")
        name = v.get("name", "")
        subnet = v.get("subnet") or v.get("prefix") or f"10.{octet2}.{vid}.0/24"
        rows += (
            f"<tr><td><code>{esc(vid)}</code></td>"
            f"<td>{esc(name)}</td>"
            f"<td><code>{esc(subnet)}</code></td></tr>"
        )
    return (
        "<table><tr><th>VLAN ID</th><th>Name</th><th>Subnet</th></tr>"
        f"{rows}</table>"
    )


def acls_section(spec):
    acls = spec.get("acl") or spec.get("acls") or []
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


def yang_section(yang_path="week8/wic2005-intent.yang"):
    if os.path.exists(yang_path):
        with open(yang_path, encoding="utf-8") as f:
            content = f.read().rstrip()
        if content:
            return (
                f'<p class="file">{esc(yang_path)}</p>\n'
                f'<details open><summary>Show / hide YANG module</summary>'
                f'<pre id="yang-model">{esc(content)}</pre></details>'
            )
    print(f"WARNING: {yang_path} is missing or empty")
    return f'<pre id="yang-model" class="missing">Missing: {esc(yang_path)}</pre>'


def tests_section(tests_dir="week8/tests"):
    files = sorted(glob.glob(os.path.join(tests_dir, "*.yaml")))
    if not files:
        print(f"WARNING: no YAML fixtures found in {tests_dir}")
        return f'<p class="missing">No test fixtures found in {esc(tests_dir)}</p>', 0

    rows = ""
    for path in files:
        fname = os.path.basename(path)
        stem = os.path.splitext(fname)[0]
        if stem.startswith("bad-"):
            expected = '<span class="badge fail">Reject (FAIL)</span>'
            case_desc = stem[4:].replace("-", " ")
        else:
            expected = '<span class="badge pass">Accept (PASS)</span>'
            case_desc = "valid baseline intent" if stem == "good" else stem.replace("-", " ")
        rows += (
            f"<tr><td><code>{esc(fname)}</code></td>"
            f"<td>{expected}</td>"
            f"<td>{esc(case_desc)}</td></tr>"
        )
    table = (
        "<table><tr><th>Fixture</th><th>Expected Result</th><th>Constraint Tested</th></tr>"
        f"{rows}</table>"
    )
    return table, len(files)


def evidence_section(ev_id, path, title):
    content = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            content = f.read().rstrip()
    if content:
        body = f'<pre id="evidence-{ev_id}">{esc(content)}</pre>'
    else:
        print(f"WARNING: {path} is missing or empty")
        body = f'<pre id="evidence-{ev_id}" class="missing">Missing: {esc(path)}</pre>'
    return f'<h3>{esc(title)}</h3>\n<p class="file">{esc(path)}</p>\n{body}'


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>YANG Intent Gate {last4}: schema validation &amp; sync</title>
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
  summary {{ cursor: pointer; font-size: .9rem; color: #374151; margin-bottom: .4rem; }}
  .badge {{ display: inline-block; font-size: .78rem; font-weight: 600; padding: .1rem .45rem; border-radius: .25rem; }}
  .badge.pass {{ background: #dcfce7; color: #166534; }}
  .badge.fail {{ background: #fee2e2; color: #991b1b; }}
  .page-navigation {{ display: flex; justify-content: space-between; align-items: center; gap: 1rem; width: 100%; margin-bottom: 1rem; }}
  .page-navigation a:last-child {{ text-align: right; }}
  @media (max-width: 520px) {{ .page-navigation {{ flex-wrap: wrap; }} }}
</style>
</head>
<body>
<div class="page-navigation">
     <a href="../week7/">←Week 7: intent sync</a>
     <a href="../week9/">Week 9→</a>
</div>
<h1>YANG data modeling &amp; pre-flight intent validation</h1>
<p class="meta">Student ID ending {last4} · generated from <code>{source}</code>, <code>{yang_path}</code>, and <code>{readme_path}</code> by <code>make_page8.py</code> on {today}</p>
<p id="summary">Schema-gated reconciliation of {n_vlans} VLANs and {n_acls} ACL entries on <code>10.{octet2}.0.0/16</code> using <code>{yang_path}</code>, verified against {n_tests} positive and negative validation fixtures before API execution.</p>

<h2>Desired Intent (<code>{source}</code>)</h2>
<h3>VLANs</h3>
<section id="vlans">{vlans}</section>
<h3>ACL Entries</h3>
<section id="acls">{acls}</section>

<h2>YANG Intent Schema (<code>{yang_path}</code>)</h2>
<section id="yang">{yang_html}</section>

<h2>Validation Fixtures (<code>week8/tests/</code>)</h2>
<section id="tests">{tests_html}</section>

<h2>Evidence from <code>validate.py</code> and <code>sync.py</code> runs</h2>
<section id="evidence">{evidence}</section>

<h2>Design and Implementation Explanation (from <code>{readme_path}</code>)</h2>
<section id="readme-explanation">{readme_html}</section>

<script type="application/json" id="intent-data">{data}</script>
</body>
</html>
"""


def main():
    source = sys.argv[1] if len(sys.argv) >= 2 else "week8/intent.yaml"
    readme_path = sys.argv[2] if len(sys.argv) >= 3 else "week8/README.md"
    yang_path = sys.argv[3] if len(sys.argv) >= 4 else "week8/wic2005-intent.yang"

    with open(source, encoding="utf-8") as f:
        raw_spec = yaml.safe_load(f) or {}

    spec = extract_intent(raw_spec)
    last4 = str(spec.get("student_id_last4", "4883"))
    octet2 = int(last4[2:]) if len(last4) >= 4 and last4[2:].isdigit() else 83
    vlans = spec.get("vlans", [])
    acls = spec.get("acl") or spec.get("acls") or []
    tests_html, n_tests = tests_section("week8/tests")

    os.makedirs("docs/week8", exist_ok=True)
    out_path = "docs/week8/index.html"

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(
            PAGE.format(
                last4=esc(last4),
                octet2=octet2,
                source=esc(source),
                yang_path=esc(yang_path),
                readme_path=esc(readme_path),
                today=datetime.date.today().isoformat(),
                n_vlans=len(vlans),
                n_acls=len(acls),
                n_tests=n_tests,
                vlans=vlans_section(spec),
                acls=acls_section(spec),
                yang_html=yang_section(yang_path),
                tests_html=tests_html,
                evidence="\n".join(evidence_section(*e) for e in EVIDENCE),
                readme_html=readme_section(readme_path),
                data=json.dumps(raw_spec, indent=2).replace("</", "<\\/"),
            )
        )
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()