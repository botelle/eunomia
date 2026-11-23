#!/usr/bin/env python3
"""The system view — eunomia as a control plane, not a pipeline.

`plan-dispatch-flow.svg` follows ONE plan from request to merge. That is the
part of eunomia that looks like any single-agent workflow, and on its own it
hides what the repo is for: many people filing plans at once, and the system
deciding which of them may run, running them side by side without collisions,
and getting each one through independent review.

This figure is that view. Five columns, left to right: where plans come from,
the plan gate, the scheduler, the parallel lanes, review and merge. A band
underneath carries what holds it together: the record, the watchdog, and the
question path back to a person.

Plain English (no `lease`, `worktree`, `seat`),
one colour axis (who acts), the badge repeats it in text so the figure survives
greyscale. A stacked card means many of these run at once.

    python3 gen-system-view.py
    python3 check-svg-layout.py system-view.svg
"""

VERSION = "1.1 DRAFT"
DATE = "2026-11-20"
AUTHOR = "Fleet Operator"

H = 1180   # a placeholder; the real height is computed from the layout
COLW, GAP, X0 = 292, 60, 40
COLX = [X0 + i * (COLW + GAP) for i in range(5)]   # left edge of each column
TOP = 300                                           # first row of boxes
GUTTER = COLX[4] + COLW + 42                        # right-hand return gutter
W = GUTTER + 50                                     # the band ends 10px past the gutter

AGENT = ("#1d4ed8", "#eef2fd", "AGENT")
MECH  = ("#4a5560", "#f2f3f4", "MECHANICAL")
HUMAN = ("#6b21a8", "#f7f0fc", "HUMAN")
LINE = "#8a9099"

CHAR = 0.53          # average glyph width as a fraction of font size


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def wrap(text, width_px, size):
    per = int(width_px / (size * CHAR))
    out, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if len(trial) > per and cur:
            out.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        out.append(cur)
    return out


def need(w, head, body):
    """Height a box needs for its badge, headline and body at this width."""
    return 64 + 33 * len(wrap(head, w - 40, 27)) + 4 + 27 * len(wrap(body, w - 40, 21)) - 13


class Svg:
    def __init__(self):
        self.o = []

    def add(self, s):
        self.o.append(s)

    def text(self, x, y, s, cls, fill=None, anchor=None):
        f = ' fill="%s"' % fill if fill else ""
        a = ' text-anchor="%s"' % anchor if anchor else ""
        self.add('<text class="%s" x="%d" y="%d"%s%s>%s</text>' % (cls, x, y, f, a, esc(s)))

    def box(self, x, y, w, h, actor, head, body, stacked=False):
        stroke, fill, badge = actor
        if stacked:     # two cards behind: many of these at once
            for k in (2, 1):
                self.add('<rect x="%d" y="%d" width="%d" height="%d" rx="10" fill="%s" '
                         'stroke="%s" stroke-width="2" opacity="0.55"/>'
                         % (x + 10 * k, y - 10 * k, w, h, fill, stroke))
        self.add('<rect x="%d" y="%d" width="%d" height="%d" rx="10" fill="%s" stroke="%s" '
                 'stroke-width="3"/>' % (x, y, w, h, fill, stroke))
        self.text(x + 20, y + 30, badge, "badge", fill=stroke)
        ty = y + 64
        for line in wrap(head, w - 40, 27):
            self.text(x + 20, ty, line, "h")
            ty += 33
        ty += 4
        for line in wrap(body, w - 40, 21):
            self.text(x + 20, ty, line, "b")
            ty += 27
        assert ty - 27 + 14 <= y + h, "box too short for its text: %r (needs %d, has %d)" % (
            head, ty - 27 + 14 - y, h)

    def poly(self, pts, arrow=True):
        for (a, b), (c, d) in zip(pts, pts[1:]):
            assert a == c or b == d, "slanted connector %r" % ((a, b, c, d),)
        d = "M%d %d " % pts[0] + " ".join("L%d %d" % p for p in pts[1:])
        m = ' marker-end="url(#a)"' if arrow else ""
        self.add('<path d="%s" stroke="%s" stroke-width="2.5" fill="none"%s/>' % (d, LINE, m))

    def edge_label(self, x, y, s):
        self.text(x, y, s, "el", anchor="middle")


def build():
    s = Svg()
    s.add('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" '
          'font-family="-apple-system, BlinkMacSystemFont, \'Helvetica Neue\', Arial, sans-serif">'
          % (W, H, W, H))
    s.o[0] = s.o[0].replace('0 0 %d %d' % (W, H), '0 0 %d @H@' % W).replace('height="%d"' % H, 'height="@H@"')
    s.add('''<style>
 .t{font-size:40px;font-weight:700;fill:#1c1c1c}
 .st{font-size:24px;fill:#5c6670}
 .meta{font-size:20px;fill:#8a9099}
 .col{font-size:19px;font-weight:700;letter-spacing:.08em;fill:#8a9099}
 .h{font-size:27px;font-weight:700;fill:#1c1c1c}
 .b{font-size:21px;fill:#3d454d}
 .badge{font-size:15px;font-weight:700;letter-spacing:.09em}
 .lg{font-size:20px;fill:#3d454d}
 .el{font-size:18px;font-style:italic;fill:#5c6670}
 .note{font-size:19px;fill:#8a9099;font-style:italic}
</style>''')
    s.add('<defs><marker id="a" viewBox="0 0 10 8" refX="9" refY="4" markerWidth="9" '
          'markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 4 L0 8 z" fill="%s"/>'
          '</marker></defs>' % LINE)
    s.add('<rect class="bg" width="%d" height="@H@" fill="#ffffff"/>' % W)

    # title block
    s.text(40, 62, "eunomia — the system view", "t")
    s.text(40, 98, "Many people file plans at once. The system decides which can run, runs them "
                   "side by side without collisions, and gets each one through independent review.", "st")
    s.text(40, 128, "v%s · %s · %s" % (VERSION, DATE, AUTHOR), "meta")

    # legend
    lx, ly = 40, 160
    s.text(lx, ly + 18, "Legend", "lg")
    x = lx + 92
    for (stroke, fill, name) in (AGENT, MECH, HUMAN):
        s.add('<rect x="%d" y="%d" width="22" height="22" rx="4" fill="%s" stroke="%s" '
              'stroke-width="3"/>' % (x, ly, fill, stroke))
        s.text(x + 32, ly + 18, name.capitalize(), "lg")
        x += 32 + len(name) * 12 + 40
    s.add('<rect x="%d" y="%d" width="22" height="22" rx="4" fill="#ffffff" stroke="%s" '
          'stroke-width="2" opacity="0.7"/>' % (x + 6, ly - 6, LINE))
    s.add('<rect x="%d" y="%d" width="22" height="22" rx="4" fill="#ffffff" stroke="%s" '
          'stroke-width="2"/>' % (x, ly, LINE))
    s.text(x + 40, ly + 18, "Stacked: many run at once", "lg")

    # column headings
    for cx, head in zip(COLX, ("WHERE PLANS COME FROM", "THE PLAN GATE", "THE SCHEDULER",
                               "PARALLEL LANES", "REVIEW AND MERGE")):
        s.text(cx, TOP - 46, head, "col")

    def sized(x, y, actor, head, body, w=COLW, **kw):
        h = need(w, head, body) + 18
        s.box(x, y, w, h, actor, head, body, **kw)
        return (x, y, w, h)

    ROWGAP = 70

    # ---- column A: sources
    a1 = sized(COLX[0], TOP, AGENT, "Planning sessions",
               "Anyone with a session describes a feature. The session writes it up as a plan "
               "and files it as a pull request.", stacked=True)
    a2 = sized(COLX[0], a1[1] + a1[3] + ROWGAP, AGENT, "Intake",
               "Requests from outside, by text or call, become draft plans filed the same way.")

    # ---- column B: plan gate
    b1 = sized(COLX[1], TOP, AGENT, "Plan review",
               "A model reviews each plan: what to build, and which local patterns must not be "
               "copied.", stacked=True)
    b2 = sized(COLX[1], b1[1] + b1[3] + ROWGAP, HUMAN, "A person merges the plan",
               "Merging is the go signal. Nothing is scheduled any other way.")

    # A -> B : fan-in on a bus between the columns
    ay1 = a1[1] + 120
    ay2 = a2[1] + a2[3] // 2
    bus = COLX[0] + COLW + GAP // 2
    back = 20                       # the stacked cards stick out this far to the right
    s.poly([(a1[0] + COLW + back, ay1), (b1[0], ay1)])
    s.poly([(a2[0] + COLW, ay2), (bus, ay2), (bus, ay1)], arrow=False)
    # B1 -> B2
    s.poly([(b1[0] + COLW // 2, b1[1] + b1[3]), (b2[0] + COLW // 2, b2[1])])
    s.edge_label(b1[0] + COLW // 2 + 64, b1[1] + b1[3] + 42, "approved")

    # ---- column D first: the lanes set the height of the middle of the figure
    lane_body = "Its own copy of the repo. One model writes the code, another the tests."
    lh = need(COLW, "Lane 1", lane_body) + 18
    lanes = []
    for i in range(3):
        lanes.append(sized(COLX[3], TOP + i * (lh + 40), AGENT, "Lane %d" % (i + 1), lane_body))
    lys = [ln[1] + ln[3] // 2 for ln in lanes]
    mid_bottom = lanes[-1][1] + lanes[-1][3]

    # ---- column C: scheduler, as tall as the lanes
    sched_body = ("A merged plan runs only when the plans it depends on are done, no other "
                  "running work holds the same files, the models it needs are not at a usage "
                  "limit, and the repo's policy allows them. Otherwise it waits, and says why.")
    c = (COLX[2], TOP, COLW, max(mid_bottom - TOP, need(COLW, "Decides what may run", sched_body) + 18))
    s.box(*c, MECH, "Decides what may run", sched_body)
    cy = b2[1] + b2[3] // 2
    s.poly([(b2[0] + COLW, cy), (c[0], cy)])
    s.edge_label(b2[0] + COLW + GAP // 2, cy - 12, "go")

    # C -> lanes : one stem, a bus, a drop into each lane
    dbus = COLX[2] + COLW + GAP // 2
    s.poly([(c[0] + COLW, lys[1]), (dbus, lys[1])], arrow=False)
    s.poly([(dbus, lys[0]), (dbus, lys[2])], arrow=False)
    for y in lys:
        s.poly([(dbus, y), (COLX[3], y)])

    # ---- column E: review and merge
    e1 = sized(COLX[4], TOP, AGENT, "Independent reviewers",
               "One or two per repo, each on its own account; an autonomous repo needs two. "
               "Five rounds by default, then it stops and goes to a person.")
    e2 = sized(COLX[4], e1[1] + e1[3] + 40, MECH, "Autonomous repo",
               "A program merges once both reviewers approve and CI is green.")
    e3 = sized(COLX[4], e2[1] + e2[3] + 30, HUMAN, "Critical repo",
               "A person merges every pull request.")
    # lanes -> E1 : fan-in
    ebus = COLX[3] + COLW + GAP // 2
    for y in lys[1:]:
        s.poly([(COLX[3] + COLW, y), (ebus, y)], arrow=False)
    s.poly([(ebus, lys[2]), (ebus, lys[0])], arrow=False)
    s.poly([(COLX[3] + COLW, lys[0]), (e1[0], lys[0])])
    s.edge_label(ebus, lys[0] - 12, "PR")
    # E1 -> E2 / E3 : split down the right-hand gutter
    ey = e1[1] + 60
    e2y = e2[1] + e2[3] // 2
    e3y = e3[1] + e3[3] // 2
    s.poly([(e1[0] + COLW, ey), (GUTTER, ey), (GUTTER, e3y)], arrow=False)
    s.poly([(GUTTER, e2y), (e2[0] + COLW, e2y)])
    s.poly([(GUTTER, e3y), (e3[0] + COLW, e3y)])

    # ---- the band underneath
    by = max(mid_bottom, e3[1] + e3[3], a2[1] + a2[3], b2[1] + b2[3]) + 60
    bw = GUTTER + 10 - 40
    third = (bw - 48 - 40) // 3
    items = [
        (MECH, "One record",
         "Every claim, review, merge and release is written to one log, and every merge "
         "leaves a change record."),
        (MECH, "A watchdog",
         "A run that stalls or is interrupted is resumed. Work stopped by a usage limit is "
         "retried once the limit resets."),
        (HUMAN, "Questions go to a person",
         "A model that hits an ambiguity stops and asks on its pull request. A person's "
         "answer resumes it."),
    ]
    ih = max(need(third, h_, b_) for _, h_, b_ in items) + 18
    bh = ih + 76
    s.add('<rect class="band" x="40" y="%d" width="%d" height="%d" rx="12" fill="#f7f8f9" '
          'stroke="#c9ced4" stroke-width="2"/>' % (by, bw, bh))
    s.text(64, by + 38, "UNDERNEATH EVERY STEP", "col")
    for i, (actor, head, body) in enumerate(items):
        s.box(64 + i * (third + 20), by + 56, third, ih, actor, head, body)

    s.text(40, by + bh + 44, "On an autonomous repo, merging the plan is the only approval a "
                             "person gives. Every other decision here is made by a program or "
                             "a model, and recorded.", "note")
    height = by + bh + 70
    s.add("</svg>")
    s.o = [line.replace("@H@", str(height)) for line in s.o]
    return "\n".join(s.o) + "\n"


if __name__ == "__main__":
    import os
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "system-view.svg")
    with open(out, "w") as f:
        f.write(build())
    print(out)
