#!/usr/bin/env python3
"""Plan-dispatch flow, v1.13 — ignition gate, implementation lane, black-box test lanes, and hosts.

Publishable by construction: no third-party name, no client name, and no
per-repo enrollment example. What a repo decided is its own business; what the
MECHANISM is can be shown to anyone. Keep it that way — a diagram that has to be
sanitised before it is shown is a diagram nobody shows.

The step boxes take their title and actor mark from config/dispatch-steps.json
(plan 0289), by step id. Positions, sizes, body lines, notes, badges, host pills
and arrows are drawn here.
"""
import json
import sys
from pathlib import Path

# Beside the tree this file sits in; failing that, the list under the directory the
# generator is run from (tests/test_svg_layout.py runs a copy of it in a bare directory).
LIST = Path(__file__).resolve().parents[2] / "config" / "dispatch-steps.json"
if not LIST.exists():
    LIST = Path.cwd() / "config" / "dispatch-steps.json"
STEPS = {s["id"]: s for s in json.loads(LIST.read_text())["steps"]}
drawn = {}   # step id -> number of boxes drawn for it

W, H = 1900, 2150
out = []
def e(s): out.append(s)


def x(s):
    """Escape text destined for an SVG text node.

    Without this, a label containing `~/dev/<repo>` is parsed as an element and
    the whole document fails to load — the geometry checker never even runs,
    because there is no tree to check. Cheaper to escape everything than to
    remember which strings are safe."""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

def box(bx, y, w, h, kind, step, lines=(), note=(), badge=None):
    """`act` is the ACTOR axis, orthogonal to `kind`'s build state: who performs
    this step. "agent" means a model runs here and its choice is configurable;
    "mech" means the step's guarantees are code and there is no model to choose;
    "human" is a gate. It is drawn because the per-repo model settings are
    exactly the "agent" rows and nothing else — see ADR-0009.

    `step` is the box's id in config/dispatch-steps.json; `title` and the actor
    mark come from that entry, so the list and the drawing cannot drift."""
    if step not in STEPS:
        sys.exit(f"gen-plan-dispatch-flow: a box names step {step!r}, which config/dispatch-steps.json does not have")
    drawn[step] = drawn.get(step, 0) + 1
    if drawn[step] > len(STEPS[step]["boxes"]):
        sys.exit(f"gen-plan-dispatch-flow: step {step!r} has more boxes drawn than config/dispatch-steps.json lists")
    title = STEPS[step]["boxes"][drawn[step] - 1]
    act = STEPS[step]["actor"]
    e(f'<rect class="{kind}" data-step="{step}" x="{bx}" y="{y}" width="{w}" height="{h}" rx="8"/>')
    ty = y + 24
    if act:
        cls = {"agent": "actA", "mechanical": "actM", "human": "actH"}[act]
        txt = {"agent": "AGENT", "mechanical": "MECHANICAL", "human": "HUMAN"}[act]
        e(f'<text class="{cls}" x="{bx+w-16}" y="{ty}" text-anchor="end">{txt}</text>')
    if badge:
        e(f'<text class="badge {kind}b" x="{bx+16}" y="{ty}">{x(badge)}</text>'); ty += 22
    e(f'<text class="h" x="{bx+16}" y="{ty}">{x(title)}</text>'); ty += 21
    for ln in lines:
        e(f'<text class="b" x="{bx+16}" y="{ty}">{x(ln)}</text>'); ty += 17
    ty += 3
    for ln in note:
        e(f'<text class="n" x="{bx+16}" y="{ty}">{x(ln)}</text>'); ty += 15

def poly(pts, cls="fl"):
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        assert abs(x0-x1) < .01 or abs(y0-y1) < .01, f"not orthogonal: {(x0,y0)}->{(x1,y1)}"
    d = f"M{pts[0][0]},{pts[0][1]}" + "".join(f" L{x},{y}" for x, y in pts[1:])
    e(f'<path class="{cls}" d="{d}"/>')

def label(lx, y, s, cls="n", anchor="start"):
    e(f'<text class="{cls}" x="{lx}" y="{y}" text-anchor="{anchor}">{x(s)}</text>')

e(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
  'font-family="-apple-system, BlinkMacSystemFont, \'Helvetica Neue\', Arial, sans-serif">')
e('''<style>
 .t{font-size:27px;font-weight:700;fill:#1c1c1c}
 .sub{font-size:14px;fill:#5c6670}
 .h{font-size:15px;font-weight:700;fill:#1c1c1c}
 .b{font-size:13px;fill:#222}
 .n{font-size:11.5px;fill:#5c6670;font-style:italic}
 .badge{font-size:9.5px;font-weight:700;letter-spacing:.06em}
 .shipb{fill:#1a7f47}.partb{fill:#a86a00}.todob{fill:#1d4ed8}.gateb{fill:#6b21a8}.testb{fill:#9a3412}
 .zone{fill:#f4f2ee;stroke:#ddd8cf;stroke-width:1.5}
 .ship{fill:#eaf7ef;stroke:#1a7f47;stroke-width:2}
 .part{fill:#fdf3e0;stroke:#a86a00;stroke-width:2}
 .todo{fill:#eaf0ff;stroke:#1d4ed8;stroke-width:2}
 .test{fill:#fdeee6;stroke:#9a3412;stroke-width:2}
 .gate{fill:#f5ecfd;stroke:#6b21a8;stroke-width:2}
 .plain{fill:#ffffff;stroke:#9aa0a6;stroke-width:1.5}
 .panel{fill:#f7f7f9;stroke:#cccccc;stroke-width:1.5}
 .fl{fill:none;stroke:#444;stroke-width:2.2;marker-end:url(#a)}
 .ret{fill:none;stroke:#1d4ed8;stroke-width:2;stroke-dasharray:7 5;marker-end:url(#ab)}
 .bus{fill:none;stroke:#444;stroke-width:2.2}
 .fail{fill:none;stroke:#b91c1c;stroke-width:2;stroke-dasharray:7 5;marker-end:url(#af)}
 .actA{font-size:9.5px;letter-spacing:.09em;font-weight:700;fill:#7c3aed}
 .actM{font-size:9.5px;letter-spacing:.09em;font-weight:700;fill:#6b7280}
 .host{fill:#ffffff;stroke:#1c1c1c;stroke-width:1.3}
 .hostp{fill:#ffffff;stroke:#1c1c1c;stroke-width:1.3;stroke-dasharray:4 3}
 .hp{font-size:10.5px;font-weight:600;fill:#1c1c1c}
 .actH{font-size:9.5px;letter-spacing:.09em;font-weight:700;fill:#a21caf}
</style>
<defs>
 <marker id="a" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">
  <path d="M0,0 L10,4 L0,8 z" fill="#444"/></marker>
 <marker id="ab" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">
  <path d="M0,0 L10,4 L0,8 z" fill="#1d4ed8"/></marker>
 <marker id="af" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">
  <path d="M0,0 L10,4 L0,8 z" fill="#b91c1c"/></marker>
</defs>''')
e(f'<rect class="bg" x="0" y="0" width="{W}" height="{H}" fill="#ffffff"/>')

label(950, 52, "Plan dispatch — the gate, the lane, and black-box tests", "t", "middle")
label(950, 76, "Version 1.13 — 2026-12-10 by Fleet Operator", "sub", "middle")
label(60, 46, "Tracing: one feature plan, from draft to merge.", "n")
label(60, 62, "Every repository has a test lane. Who tests and who reviews is per-repo configuration (ADR-0013).", "n")
label(60, 78, "The implementation and test lanes are built; the ignition gate (plan 0015, still draft) is not.", "n")

# legend
e('<rect class="panel" x="1560" y="96" width="300" height="352" rx="8"/>')
label(1578, 124, "Legend", "h")
ly = 144
for cls, txt in (("ship", "shipped"), ("part", "partly built"),
                 ("todo", "specified, not built"), ("test", "third-party model"),
                 ("gate", "human gate (Minos)")):
    e(f'<rect class="{cls}" x="1578" y="{ly}" width="26" height="15" rx="3"/>')
    label(1614, ly + 12, txt, "b"); ly += 24
poly([(1578, ly + 8), (1604, ly + 8)], "fl"); label(1614, ly + 12, "flow", "b"); ly += 24
poly([(1578, ly + 8), (1604, ly + 8)], "ret"); label(1614, ly + 12, "return path", "b"); ly += 24
poly([(1578, ly + 8), (1604, ly + 8)], "fail"); label(1614, ly + 12, "a run that failed", "b"); ly += 26
label(1578, ly + 12, "AGENT", "b"); label(1672, ly + 12, "a model runs here", "b"); ly += 18
label(1578, ly + 12, "MECHANICAL", "b"); label(1672, ly + 12, "code; no model", "b"); ly += 18
label(1578, ly + 12, "HUMAN", "b"); label(1672, ly + 12, "a person decides", "b")

# --- row 1
box(140, 150, 360, 156, "ship", "planning",
    ["A prompt from any stakeholder. Opus turns", "it into one plan file per feature, opened", "as a plan PR."],
    ["Via the gateway it also routes architecture,", "security and privacy questions to a human", "BEFORE there is a plan to review."], "SHIPPED")
# mopsus sits under the planning session on purpose: a failure re-enters the
# flow the same way new work does — through a human, reachable through the gateway — and
# drawing it anywhere else hides that they are one door.
box(140, 360, 360, 150, "ship", "failure-handle",
    ["Composes a brief from the failed run and", "pages it with a handle. Opens a session", "holding the plan, the reason and the log."],
    ["Per repo: escalate (built) | mechanical | triage.", "It decides nothing and acts on nothing."], "SHIPPED")
# The failure path: up the left margin, into mopsus, and out to a human.
poly([(140, 1470), (80, 1470), (80, 435), (136, 435)], "fail")
label(88, 1430, "failures", "n")
poly([(320, 360), (320, 314)], "ret")
label(330, 336, "a handle, via the gateway or a page", "n")

e('<rect class="zone" x="580" y="150" width="420" height="180" rx="8"/>')
label(596, 174, "plans/ on a branch", "h")
for i, (nm, sub, strong) in enumerate([
        ("plan.md", "umbrella — never ignites", False),
        ("0015-feat-a.md", "status: ready", True),
        ("0016-feat-b.md", "status: ready", True),
        ("0017-feat-c.md", "status: draft", False)]):
    yy = 186 + i * 34
    hl = ' stroke="#1a7f47" stroke-width="2"' if strong else ''
    e(f'<rect class="plain" x="596" y="{yy}" width="388" height="30" rx="4"{hl}/>')
    label(608, yy + 20, nm, "b"); label(976, yy + 20, sub, "n", "end")
poly([(500, 216), (576, 216)])
box(1080, 176, 360, 96, "gate", "merge-plan-md",
    ["Documentation only.", "Nothing ignites."])
poly([(1000, 224), (1076, 224)])

poly([(790, 330), (790, 376)])
box(580, 380, 420, 120, "ship", "plan-review",
    ["APPROVE, or a blocking question a human", "must answer before anything ignites."])
poly([(790, 500), (790, 546)])
box(580, 550, 420, 90, "gate", "merge-plan",
    ["Necessary, and no longer sufficient."])
poly([(790, 640), (790, 686)])
box(580, 690, 420, 168, "todo", "ignition",
    ["a. APPROVED at the MERGED PR's head SHA", "b. no blocking question left unanswered",
     "c. spec_impact covered by the plan's paths"],
    ["Three checks at once, one message on failure.", "Could-not-tell is never rendered as refused."], "TO BUILD")

# split
poly([(790, 858), (790, 906)], "bus")
poly([(350, 906), (1230, 906)], "bus")
poly([(350, 906), (350, 942)])
poly([(1230, 906), (1230, 942)])
label(800, 898, "one plan, two lanes", "n")

# --- implementation lane
box(140, 946, 420, 116, "ship", "implementation-lane",
    ["The plan, the repo, a lease, a worktree.", "Opens its own branch and PR."], (), "SHIPPED")
poly([(350, 1062), (350, 1108)])
box(140, 1112, 420, 104, "ship", "implementation-session",
    ["Runner per run, default sub-sonnet. Same", "plan, other runner = a bakeoff arm."])
poly([(350, 1216), (350, 1262)])
box(140, 1266, 420, 104, "ship", "review",
    ["Per-repo passes, default 5. Exhausted is", "a hard stop that pages a human."])
poly([(140, 1318), (100, 1318), (100, 1164), (136, 1164)], "ret")
label(62, 1247, "fix", "n")
poly([(350, 1370), (350, 1416)])
box(140, 1420, 420, 100, "gate", "merge-code",
    ["Records which test lanes ran — a PR that", "silently lost them is a false green."])

# --- test lane
box(1020, 946, 420, 296, "ship", "test-lane",
    ["No flag in config/repos.conf gates this: every repo", "has a test lane. Which runner holds `tester` is the",
     "disclosure decision, made per repo in fleet-models.",
     "Ordinal 1 resolves from the repo's own row, else the", "'default' row (`sub-opus` — Anthropic, which already",
     "holds the code, so the default discloses nothing new)."],
    ["Bundle builder — first party. Generated contract only:", "OpenAPI or --help, event names, config keys, harness",
     "entry. No source. Nothing is present unless code put", "it there."], "SHIPPED")
poly([(1230, 1242), (1230, 1276)], "bus")
poly([(1120, 1276), (1340, 1276)], "bus")
poly([(1120, 1276), (1120, 1312)])
poly([(1340, 1276), (1340, 1312)])
box(1020, 1316, 200, 96, "test", "tester", ["black-box.", "Sees the bundle,", "never the code."])
box(1240, 1316, 200, 96, "test", "tester", ["black-box.", "Same bundle,", "same question."])
poly([(1120, 1412), (1120, 1444)], "bus")
poly([(1340, 1412), (1340, 1444)], "bus")
poly([(1120, 1444), (1340, 1444)], "bus")
poly([(1230, 1444), (1230, 1480)])
box(1020, 1484, 420, 130, "ship", "test-pull-request",
    ["Both suites, plus where the two vendors", "disagreed — and any spec gaps they hit."],
    ["The models hold no token and write nothing."], "SHIPPED")
poly([(1230, 1614), (1230, 1660)])
box(1020, 1664, 420, 100, "gate", "second-approval",
    ["A second human, who reads the spec and", "the tests and never the implementation."])

# --- meet once
poly([(350, 1520), (350, 1860), (616, 1860)])
poly([(1230, 1764), (1230, 1860), (984, 1860)])
box(620, 1800, 360, 120, "ship", "meeting",
    ["The tests run against the code in a", "scratch worktree."],
    ["A failure names both SHAs. Neither side", "adjudicates it alone."])
poly([(800, 1920), (800, 1966)])
box(620, 1970, 360, 130, "ship", "mediator",
    ["Reads the ADR and returns content:", "which side is wrong, and a draft plan."],
    ["Holds no token. The wrapper posts and opens."])
poly([(616, 2035), (564, 2035)])
box(140, 1970, 420, 130, "ship", "follow-up",
    ["Spec gaps and non-blocking findings.", "Nothing arms until a human merges it."],
    ["The ADR is the referee: the only artefact both", "sides read and neither wrote."])
poly([(140, 2035), (60, 2035), (60, 595), (576, 595)], "ret")
label(72, 2128, "re-enters at ③ — the fleet never arms itself", "n")

# --- panels
e('<rect class="panel" x="1560" y="460" width="300" height="304" rx="8"/>')
label(1578, 488, "Why they never see the code", "h")
for i, s in enumerate(["A tester who reads the source writes", "tests shaped by it. QA works from the", "requirement and the interface.", "",
                       "So the bundle is an allowlist of", "generated artifacts, not the tree with", "things removed. Filtering means", "deciding what to strip and being", "wrong once; generating means nothing", "is there unless code put it there.", "",
                       "Two vendors on one bundle: where they", "disagree, the spec was ambiguous."]):
    label(1578, 514 + i * 18, s, "b")

e('<rect class="panel" x="1560" y="798" width="300" height="250" rx="8"/>')
label(1578, 826, "Where the decision lives", "h")
for i, s in enumerate(["Every repo is tested: ADR-0013, not a", "flag in config/repos.conf.", "",
                       "Who tests, who reviews: fleet-models,", "read from main. Setting either is a", "configuration change, not a merge.", "",
                       "A same-family check: recorded, not", "refused — the review or test names", "its model (ADR-0013 §5-6)."]):
    label(1578, 852 + i * 18, s, "b")

e('<rect class="panel" x="1560" y="1082" width="300" height="214" rx="8"/>')
label(1578, 1110, "What is actually built", "h")
for i, s in enumerate(["fleet-watch, the plan format,", "repo enrollment, plan review,", "the bundle, test lanes, meeting,", "mediator and mopsus: shipped.", "Orchestrator: lease, session,", "review loop, steward: shipped.",
                       "The IGNITION GATE (plan 0015, draft)", "and its dispatch", "lane are specified and not built."]):
    label(1578, 1136 + i * 18, s, "b")

# --- host pills (v1.12): where each step runs. Dashed = expected host, not built.
def pill(px, py, w, txt, planned=False, desc=None):
    e(f'<rect class="{"hostp" if planned else "host"}" x="{px}" y="{py}" width="{w}" height="18" rx="9"/>')
    label(int(px + w / 2 + .5), py + 13, txt, "hp", "middle")
    if desc:
        label(1672, py + 14, desc, "b")

pill(1578, 398, 44, "opshost", desc="the host it runs on")
pill(1578, 422, 44, "opshost", True, "expected host, not built")
pill(450, 280, 42, "opshost")                       # planning session
pill(450, 484, 42, "opshost")                       # mopsus
pill(874, 474, 118, "opshost → Anthropic")          # plan review
pill(1339, 246, 93, "phone → edgehost")              # merge plan.md
pill(899, 614, 93, "phone → edgehost")               # merge the plan
pill(886, 832, 106, "opshost (planned)", True)      # ignition gate
pill(510, 1036, 42, "opshost")                      # implementation lane
pill(350, 1190, 202, "opshost · ollama: cihost, gpuhost")   # implementation session
pill(408, 1344, 144, "opshost → model vendors")     # review
pill(459, 1494, 93, "phone → edgehost")              # merge the code
pill(1390, 1216, 42, "opshost")                     # test lane
pill(1170, 1386, 42, "opshost")                     # Antigravity
pill(1390, 1386, 42, "opshost")                     # Codex
pill(1326, 1588, 106, "opshost")    # test PR
pill(1339, 1738, 93, "phone → edgehost")             # second approval
pill(866, 1894, 106, "opshost")     # meeting
pill(866, 2074, 106, "opshost")     # mediator
pill(446, 2074, 106, "opshost")     # follow-up
pill(867, 158, 125, "checks: cihost CI")         # plans/ on a branch

# --- CI on every push (v1.12): the lane's push, the runner, the status checks back.
poly([(560, 1164), (616, 1164)])
label(588, 1156, "push", "n", "middle")
box(620, 1112, 360, 188, "ship", "ci",
    ["Every workflow asks for `cihost` today:", "cihost's one runner, capacity 4, with", "labels cihost and cihost-linux."],
    ["buildhost answers `ci` and `xcode`; only", "pool-canary asks for them so far."], "SHIPPED")
poly([(800, 1300), (800, 1470), (564, 1470)])
label(810, 1390, "status checks", "n")
pill(828, 1274, 144, "cihost (buildhost idle)")

e('<rect class="panel" x="1560" y="1330" width="300" height="340" rx="8"/>')
label(1578, 1358, "Where a CI step can run", "h")
for ln, cls, yy, tx in (
        ("Any host with a ci slot:", "b", 1384, 1578), ("tests, lints, plan checks", "n", 1402, 1590),
        ("Any host with an xcode slot:", "b", 1420, 1578), ("unsigned builds, simulators", "n", 1438, 1590),
        ("cihost only, until they move:", "b", 1456, 1578), ("TestFlight: the signing keychain and", "n", 1474, 1590),
        ("the App Store Connect key", "n", 1492, 1590), ("deploys: the deploy keys on cihost", "n", 1510, 1590),
        ("cihost-linux: Colima containers", "n", 1528, 1590), ("opshost: no CI runner. Simulator work", "b", 1546, 1578),
        ("by hand; fleet-sim allows 3 sims.", "b", 1564, 1578), ("Per-host, per-kind limits:", "b", 1582, 1578),
        ("eunomia config/hosts.conf.", "b", 1600, 1578), ("→ X: the model itself runs at X.", "n", 1618, 1590)):
    label(tx, yy, ln, cls)

undrawn = [i for i, st in STEPS.items() if drawn.get(i, 0) < len(st["boxes"])]
if undrawn:
    sys.exit(f"gen-plan-dispatch-flow: no box drawn for step {undrawn[0]!r} of config/dispatch-steps.json")

e("</svg>")
open(__file__.replace("gen-plan-dispatch-flow.py", "plan-dispatch-flow.svg"), "w").write("\n".join(out))
print("written")
