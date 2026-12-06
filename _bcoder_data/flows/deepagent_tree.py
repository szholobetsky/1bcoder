"""deepagent_tree — strict hierarchical decomposition, deepagent_md's own
recursive/BFS/resume/compose/web-research/--profile machinery unchanged,
only the generation prompt replaced.

deepagent_md's prompt asks for "a detailed markdown analysis" -- fine for
prose (an essay on Shakespearean drama has no obligation to keep every
depth at the same grain, and legitimately revisits a theme from a new
angle at any level). That freedom is exactly wrong for a technical
decomposition (a backlog, a module breakdown, an architecture tree): a
parent must be the literal union of its children, siblings must be the
same size/kind of thing, and nothing may be restated or preempted across
levels. deepagent_tree enforces that as a hard structural rule instead of
leaving it to how the task text happens to be phrased -- see _PROMPT below
for the exact contract (part-of not about, homogeneity, ceiling/floor,
no smearing). Use deepagent_md for documents/essays, deepagent_tree for
anything meant to become a genuine work-breakdown tree (e.g. a backlog
consumed downstream by deepagent_spec -> deepagent_task -> deepagent_architect).

Builds a folder of .md files by expanding a topic tree depth-first.
Each node calls the LLM once; deeper levels decompose their parent into
homogeneous, mutually exclusive sub-parts. Optional --web or --rag injects
source material before each generation call.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 GENERATE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Usage:
  /flow deepagent_tree <task> [flags] [plan: l1,l2,l3] [list: a1,a2]

Core flags:
  --maxdepth N          tree depth (default 3; 1 = index only)
  --ctx N               main LLM context in K tokens (default 6)
  --max_parent_ctx N    chars of parent section to include (default 500)
  --profile name        /parallel profile — each worker expands one branch
  --index-stop          stop right after index.md is written (check / edit it, then
                        `resume <plan>`); with a console it asks [1] approve [2] edit
                        [3] stop anyway (not in a script / with --yes)
  --question            each node also ends with QUESTIONS: (what only the customer
                        can decide), answered later by /flow deepagent_clarify

Web research flags (applied per section before generation):
  --web [N]             DDG search, N pages per section (default 3)
  --fix top:A,mid:B,last:C   extract A chars from top / middle / bottom of page
  --scan N              chunk full page and compact each chunk to N chars
                        (chunk size = ctx * 50% * 4 chars)
  --prescan             pre-filter: ask LLM if page is relevant before using it
  --ref                 collect URLs into refs.json (per node); use in compose

RAG flags (simargl local index):
  --rag [name]          project name (default: "default"); cwd = store location
  --rag-store <path>    explicit path to the simargl store root
  --rw N                RAG/web mix: N*10% RAG, (100-N*10)% web  (0-10)
                        omit → RAG wins if >=300 chars (web skipped)
                        --rw 7 = 70% RAG + 30% web
                        --rw 3 = 30% RAG + 70% web
                        --rw 0 = web only (RAG skipped)

Presets (set web defaults; explicit flags override):
  --preset quick        --web 3 --fix top:2000
  --preset balanced     --web 5 --scan 200
  --preset deep         --web 10 --scan 200 --prescan --ref

Decomposition-discipline flags (rule 6 / positional awareness, RRTrack case study):
  --noblock             disable the rule-6 (NO BARE HEADINGS) mechanical retry --
                        by default every generated node is checked for a heading
                        with no explaining sentence under it; if found, one
                        automatic retry is issued with a targeted correction
                        before falling back to a printed WARNING and keeping the
                        result. Confirmed necessary on a weak model
                        (lfm2.5:8b-a1b): it left 3/3 sub-parts of one node
                        completely bare despite the rule being explicit and
                        mandatory in the prompt -- self-policing alone isn't
                        reliable, hence the mechanical check.
  --noposition          disable the "Position in this tree: ... -- depth N of M"
                        breadcrumb line normally added to every prompt (ancestor
                        titles only, never ancestor body text -- CEILING still
                        applies). Without it the model has no way to judge
                        whether it's already deep enough to stop decomposing --
                        plausibly the real mechanism behind DEEPAGENT_SPEC.md
                        §2.3's finding that the model never stops subdividing on
                        its own; it was never told where it stood.
  --finalize ["<text>"] opt-in: at the deepest level (depth == max_depth), inject
                        <text> (or a sensible default if no text given) telling
                        the model this is the last pass before deepagent_spec's
                        own atomic-section split -- sub-parts here should be
                        finished, concrete units, not another abstract layer.
                        Off by default (unlike --noblock/--noposition, which are
                        on by default and opted OUT of).

Structure flags:
  plan: l1,l2,l3        per-depth focus labels (default: overview,analysis,implementation)
  list: a1,a2           aspect list injected into every generation prompt

  NOTE (found empirically, AnimalAlert case study — see DEEPAGENT_SPEC.md §2.3/§2.5):
  the <task> string dominates over a plan: label at the same depth, not the other
  way round. Both go into the prompt, but <task> is the FIRST sentence ("Write a
  detailed markdown analysis of: <task>...") and a plan: label is a secondary
  "Focus perspective:" line after it. Asking for architecture (plan: inter-module
  boundaries, ...) over a <task> phrased as "how to implement such system" works,
  because both point the same direction. Asking for epics/stories over that same
  implementation-flavored <task> does NOT reliably work — the epics still come out
  mechanism-shaped ("Alert Trigger Mechanism", "Scoring Workflow") no matter what
  plan: says, because <task> already committed to "how to implement." To actually
  get epic/story output, rephrase <task> itself toward user-facing capability
  framing (a product-manager/App-Store-listing framing worked — see example below),
  not just the plan: labels.

Worker flags (parallel BFS):
  --ctx-worker N        context for parallel workers (default: same as --ctx)

Generate examples:
  /flow deepagent_tree "REST API design with PostgreSQL" --maxdepth 3
  /flow deepagent_tree "Hamlet themes" --web 5 --maxdepth 3 plan: overview,analysis,evidence
  /flow deepagent_tree "heat equation in Java" --web --fix mid:1500,last:500
  /flow deepagent_tree "heat equation in Java" --preset balanced --maxdepth 2
  /flow deepagent_tree "hotel room features" --rag hotel --maxdepth 1
  /flow deepagent_tree "hotel room features" --rag hotel --rag-store C:\\MyProject --maxdepth 1
  /flow deepagent_tree "topic" --profile phones --ctx-worker 4 --maxdepth 3

  Architecture decomposition (C4-flavored: Container/Component/Code) — mechanism-first
  <task> phrasing, matching plan: labels; depth never stops on its own, cap it deliberately
  (~3-5x nodes per extra level, verified empirically — see DEEPAGENT_SPEC.md §2.3):
  /flow deepagent_tree "how to implement such system" --ctx 2 --maxdepth 4 \\
    plan: inter-module boundaries (frontend/backend/database), intra-module layers (e.g. MVC), concrete objects (class/method/route/table)

  Epic -> user story -> e2e-function decomposition — <task> itself reframed as a
  product-manager/App-Store-listing description (not "how to implement"), each plan:
  label a full instruction rather than a bare word (validated against AnimalAlert,
  see DEEPAGENT_SPEC.md §2.5 — this is the run that actually produced non-overlapping,
  vertically-sliced epics and consistently-applied "As a user..." stories):
  /flow deepagent_tree "the feature list for this app's store page, written the way a user reads it before downloading — never mentioning backend, database, or implementation details" --ctx 2 --maxdepth 3 \\
    plan: a single non-overlapping user-facing capability — named the way a product manager would name a feature on a roadmap — never a technical mechanism or system layer or a non-functional/performance concern (those are not epics), one single user story within that capability — written strictly as "As a [app user] I want [one specific action] so that [one specific benefit]" — describe exactly one thing the user does in one sitting — never combine multiple actions or backend responsibilities into one story, the complete closed end-to-end technical flow that fully implements that one story — name the actual screen or UI element — the actual API endpoint and method — the actual database fields written or read — and the exact response the user sees

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 COMPOSE  — assemble generated tree into a single document
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Usage:
  /flow deepagent_tree compose <plan_dir> [--mode MODE] [--plan] [--ref MODE] [output]

Output modes (--mode):
  flat (default)    single composed.md file
  linked            hypertext/ folder — .md files with cross-links
  html              hypertext/ folder — .html files with cross-links
  html_plain        single composed.html (flat; add --plan for anchor TOC)

Extra flags:
  --plan            also write PLAN.md hierarchical outline to stdout
  --ref all         inject per-section references after each section's prose
  --ref distinct    append deduplicated bibliography at the end of the document

Compose examples:
  /flow deepagent_tree compose plan1                             flat .md
  /flow deepagent_tree compose plan1 --mode linked               hypertext .md + cross-links
  /flow deepagent_tree compose plan1 --mode html                 hypertext .html + cross-links
  /flow deepagent_tree compose plan1 --mode html_plain --plan    single HTML with anchor TOC
  /flow deepagent_tree compose plan1 --plan                      PLAN.md outline only
  /flow deepagent_tree compose plan1 --ref all                   .md with inline references
  /flow deepagent_tree compose plan1 --ref distinct              .md with bibliography at end
  /flow deepagent_tree compose plan1 out.md                      flat to custom filename

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 RESUME  — finish an interrupted run at its ORIGINAL maxdepth
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Usage:
  /flow deepagent_tree resume <plan_dir>

The plain command (no subcommand) always creates a brand new planN via
_make_plan_dir -- re-issuing the exact same command after a kill/crash does
NOT continue the interrupted plan, it starts planN+1 from scratch. `resume`
is the fix: reloads task/plan_labels/aspects/maxdepth from
<plan_dir>/_deepagent_meta.yaml (saved on every run, before any generation
happens) and re-enters the same index+expand logic. Every node already on
disk is left untouched (same per-node skip-if-exists check the plain
command already relies on internally) -- only what's missing gets
generated. Unlike `continue`, does NOT require or accept a new plan: label
and does NOT add depth -- it fills in the SAME maxdepth the interrupted run
was already targeting.

Resume example:
  /flow deepagent_tree resume plan3

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 CONTINUE  — expand one more labeled level onto an existing tree's leaves
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Usage:
  /flow deepagent_tree continue <plan_dir> plan: <new level label>[, ...] [list: a1,a2]

Every fresh run persists its task/plan_labels/aspects/cfg to
<plan_dir>/_deepagent_meta.yaml. `continue` reads that file (no need to
retype the original task), finds the tree's *current* leaves (nodes with
no children yet), and expands each one exactly one more level using the
new plan: label(s) — instead of committing to a large --maxdepth upfront
and paying for a full extra level everywhere, even branches that didn't
need it. Sequential only — no --profile support yet.

Continue examples:
  /flow deepagent_tree continue plan3 plan: classes and methods
  /flow deepagent_tree continue plan3 plan: classes and methods list: name concrete Java types

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 OUTPUT STRUCTURE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  .1bcoder/planMD/planN/      auto-incremented project-local directory
    index.md                  top-level overview (## 1. Title sections)
    item_1.md                 expansion of section 1
    item_1.1.md               expansion of subsection 1.1
    item_1.1.1.md             ... up to --maxdepth
    refs.json                 URLs per node (created when --ref is used)
    PLAN.md                   outline (created by compose --plan)
    composed.md               flat output (compose flat)
    hypertext/                linked/html output folder
"""
import os as _os
import re as _re



def _load_agreement():
    """The plan's agreement (_agreement.py beside this flow), one instance
    per process so every deepagent flow shares its switch and budget."""
    import sys as _sys
    import importlib.util as _iu
    if "_bcoder_agreement" in _sys.modules:
        return _sys.modules["_bcoder_agreement"]
    _p = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "_agreement.py")
    _s = _iu.spec_from_file_location("_bcoder_agreement", _p)
    _m = _iu.module_from_spec(_s)
    _sys.modules["_bcoder_agreement"] = _m
    _s.loader.exec_module(_m)
    return _m

_ag = _load_agreement()

_DEFAULT_MAXDEPTH = 3

# ── prompts ───────────────────────────────────────────────────────────────────

_DECOMPOSITION_RULES = """\
"{title}" is the ABSTRACT WHOLE. Each sub-part below is a concrete PIECE of
that whole -- together, the sub-parts must exactly compose "{title}": nothing
left over, nothing added that isn't genuinely part of it.

Structure your response as 2-6 sub-parts using this exact header format:
## 1. Sub-part Title
## 2. Sub-part Title

Rules, all mandatory:
1. PART-OF, NOT ABOUT -- a sub-part must be a real constituent of "{title}",
   not a topic merely related to it. Test: if every sub-part were removed,
   would "{title}" cease to exist? If yes, the split is real. If "{title}"
   would still fully exist without one of them, that one does not belong here.
2. HOMOGENEITY -- every sub-part must be the same kind and size of thing as
   its siblings (same level of abstraction). If one sub-part is a whole
   subsystem and another is a single field or line item, that is a level
   violation -- merge or split until every sub-part matches its siblings.
3. CEILING -- do not restate, re-justify, or re-derive anything that belongs
   above "{title}" (its own parent's purpose, a sibling of "{title}", anything
   already fixed higher up -- see "Parent section context" below if present).
   If a sub-part needs one of those, name it in passing and move on.
4. FLOOR -- do not reach into anything below the sub-parts themselves
   (a sub-part's own internal breakdown, specific file names, method
   signatures, field-by-field detail, cost line items). That is for a later,
   deeper pass -- this pass stops exactly one level below "{title}".
5. NO SMEARING -- each sub-part owns a distinct slice of "{title}" with zero
   overlap. If two sub-parts would both need to describe the same concept to
   make sense, the split is wrong: merge those sub-parts, or extract the
   shared concept as its own sibling sub-part instead of repeating it.
6. NO BARE HEADINGS -- every sub-part heading must be immediately followed
   by exactly one concrete, complete sentence describing what it is. Never
   leave a heading with nothing under it -- a bare list of titles is a
   table of contents, not a decomposition. One good sentence is enough; do
   not expand into a paragraph -- but never zero sentences either.

Be specific and concrete within each sub-part's own description. No preamble,
no meta-commentary, no repetition of "{title}"'s own title."""

_PROMPT = """\
Decompose "{title}" into its direct sub-parts.
This node exists within a larger structural breakdown of: "{root_task}"
{focus_line}{aspects_block}{ctx_block}
""" + _DECOMPOSITION_RULES

_PROMPT_WEB = """\
Decompose "{title}" into its direct sub-parts.
This node exists within a larger structural breakdown of: "{root_task}"
{focus_line}{aspects_block}{ctx_block}
Use the web research below as grounding for what the sub-parts actually are
and how they're described -- reference specific facts, but the structural
rules below still govern how you split them.

""" + _DECOMPOSITION_RULES + """

{web_context}"""


# ── section parser ────────────────────────────────────────────────────────────

def _parse_sections(content: str) -> list:
    """Extract section titles from ## N. Title (or # N. Title) headers.

    The model frequently writes its FIRST real section without the leading
    number (e.g. "## Overview" instead of "## 1. Overview"), even though the
    prompt explicitly asks for "## 1. Title" — without a fallback, that
    section silently disappears from the tree: it never becomes a child
    node, its content stays orphaned inside the parent with no home of its
    own. Confirmed against real generated trees (AnimalAlert plan5): the
    single most foundational item at a level ("Core Alert Notification
    Capability" as an epic, "User Alert Initiation" as a story) was lost
    this way, every time, silently.

    Fix: treat the first ##-or-deeper heading as implicit section 1 if it
    has no number. A bare single-# heading is never treated as a section —
    that's the node's own file title line (present when re-reading an
    already-generated file on resume: `# {title}\n\n...`), not
    LLM-authored content, and must not be picked up as a phantom section.
    """
    titles = []
    first_seen = False
    for line in content.splitlines():
        m = _re.match(r'^#{1,4}\s+\d+[.)]\s+(.+)', line)
        if m:
            titles.append(m.group(1).strip())
            first_seen = True
            continue
        if not first_seen:
            m2 = _re.match(r'^#{2,4}\s+(.+)', line)
            if m2:
                titles.append(m2.group(1).strip())
                first_seen = True
    return titles


def _bare_heading_titles(content: str) -> list:
    """Mechanical check for rule 6 (NO BARE HEADINGS): return the title of
    every top-level ## N. section whose body (everything up to the next
    section heading) has no non-blank line at all.

    Confirmed necessary, not theoretical: a real run (lfm2.5:8b-a1b, weak
    model) left 3/3 sub-parts of one node completely bare -- just the three
    headings, nothing under any of them -- despite the rule being explicit
    and marked mandatory in the prompt. Small/weak models can't be trusted
    to self-police this; catching it here (same header-detection logic as
    _parse_sections, including its unnumbered-first-heading fallback) lets
    the caller retry with a precise, targeted correction instead of hoping
    the next run does better."""
    lines = content.splitlines()
    headers = []  # (line_index, title)
    first_seen = False
    for idx, line in enumerate(lines):
        m = _re.match(r'^#{1,4}\s+\d+[.)]\s+(.+)', line)
        if m:
            headers.append((idx, m.group(1).strip()))
            first_seen = True
            continue
        if not first_seen:
            m2 = _re.match(r'^#{2,4}\s+(.+)', line)
            if m2:
                headers.append((idx, m2.group(1).strip()))
                first_seen = True
    bare = []
    for k, (idx, title) in enumerate(headers):
        end = headers[k + 1][0] if k + 1 < len(headers) else len(lines)
        if not any(l.strip() for l in lines[idx + 1:end]):
            bare.append(title)
    return bare


def _build_position_line(plan_dir: str, node_id: str, depth: int, max_depth: int) -> str:
    """Breadcrumb of ancestor titles + numeric depth, e.g.:
    'Position in this tree: 2 "Depletion Logic..." > 2.4 "Configuration
    Management" > 2.4.2 (this node) -- depth 3 of 3 (maximum).'

    Deliberately titles only, never ancestor body text -- CEILING already
    forbids restating a parent's content, and full ancestor text would
    invite exactly that. This is purely positional self-awareness: without
    it the model has no way to judge whether further decomposition is still
    warranted or whether this is already about as granular as things get --
    plausibly the real mechanism behind DEEPAGENT_SPEC.md's own finding that
    the model never stops subdividing on its own (it was never told where
    it stood to begin with). Ancestors are always already generated by the
    time this is called (BFS/DFS both write parents before children), so
    _read_file_title never has to guess."""
    parts = node_id.split(".")
    crumbs = [f'{".".join(parts[:i])} "{_read_file_title(plan_dir, ".".join(parts[:i]))}"'
              for i in range(1, len(parts))]
    crumbs.append(f"{node_id} (this node)")
    return (f"Position in this tree: {' > '.join(crumbs)}  --  "
            f"depth {depth} of {max_depth} (maximum).")


_DEFAULT_FINALIZE_TEXT = (
    "This is the deepest level of decomposition allowed (max depth reached). "
    "Every sub-part you propose here must be a finished, concrete unit -- do "
    "not propose a sub-part that still obviously needs its own further "
    "breakdown before it could be built."
)


# ── plan directory ────────────────────────────────────────────────────────────

def _make_plan_dir(base: str) -> str:
    n = 1
    while True:
        d = _os.path.join(base, f"plan{n}")
        if not _os.path.exists(d):
            _os.makedirs(d)
            return _ag.use(d)
        n += 1


def _item_path(plan_dir: str, node_id: str) -> str:
    _ag.use(plan_dir)
    return _os.path.join(plan_dir, f"item_{node_id}.md")


# ── run metadata (for `continue`) ───────────────────────────────────────────

_META_FILENAME = "_deepagent_meta.yaml"


def _save_meta(plan_dir: str, task: str, plan_labels: list, aspects: list,
               maxdepth: int, use_web: bool, cfg: dict) -> None:
    import yaml as _yaml
    meta = {
        "task": task, "plan_labels": plan_labels, "aspects": aspects,
        "maxdepth": maxdepth, "use_web": use_web, "cfg": cfg or {},
    }
    try:
        with open(_os.path.join(plan_dir, _META_FILENAME), "w", encoding="utf-8") as f:
            _yaml.safe_dump(meta, f, allow_unicode=True, sort_keys=False)
    except OSError:
        pass


def _load_meta(plan_dir: str):
    import yaml as _yaml
    path = _os.path.join(plan_dir, _META_FILENAME)
    try:
        with open(path, encoding="utf-8") as f:
            return _yaml.safe_load(f)
    except (OSError, _yaml.YAMLError):
        return None


# ── live dedup index (radogast, optional) ───────────────────────────────────
# --dedup only runs in the sequential _expand() path -- BFS (--profile) can
# generate cross-branch siblings at the same tree depth concurrently, which
# would race against a single growing in-process index. Not solved here.

def _make_live_index(plan_dir: str, cfg: dict, workers=None):
    if not ((cfg or {}).get("dedup") or (cfg or {}).get("review")):
        return None
    if workers:
        print("[dedup] requested but --profile is parallel -- dedup only runs "
              "in sequential mode, skipped")
        return None
    try:
        from radogast.live_index import LivePlanIndex
    except ImportError:
        print("[dedup] requested but radogast not installed -- skipped "
              "(pip install radogast[embed])")
        return None
    live_index = LivePlanIndex(threshold=cfg.get("dedup_threshold", 0.85))
    live_index.seed(plan_dir)
    print(f"[dedup] on (threshold={live_index.threshold}, "
          f"seeded {len(live_index.ids)} existing node(s))")
    return live_index


def _dedup_context(plan_dir: str, matched_id: str, query_text: str) -> str:
    """Return the most relevant chunk of matched_id's file for query_text via
    simargl (incremental reindex + chunk search), or the whole file if
    simargl isn't installed or Stage 2 fails for any reason -- explicit
    fallback, not a bug: the corrective prompt still gets grounding either
    way, just coarser."""
    matched_path = _item_path(plan_dir, matched_id)
    try:
        whole = open(matched_path, encoding="utf-8").read()
    except OSError:
        return ""
    try:
        from simargl.indexer import index_files as _sim_index
        from simargl.searcher import search as _sim_search, get_chunk_text as _sim_get_chunk
    except ImportError:
        return whole
    store_dir = _os.path.join(plan_dir, ".simargl")
    try:
        _sim_index(plan_dir, project_id="plan", store_dir=store_dir)
        result = _sim_search(query_text[:1000], project_id="plan", mode="file",
                             store_dir=store_dir, top_n=3)
        for f in result.get("files", []):
            if _os.path.basename(f.get("path", "")) == _os.path.basename(matched_path):
                chunk = _sim_get_chunk(matched_path, f.get("chunk_n", 0),
                                       project_id="plan", store_dir=store_dir)
                if chunk:
                    return chunk
    except Exception:
        pass
    return whole


def _labels_with_new_at(base_labels: list, start_idx: int, new_labels: list) -> list:
    """Return a copy of base_labels with new_labels placed starting at
    start_idx (padding with "" as needed) — used to slot a `continue`'s new
    plan: label(s) exactly at the depth they'll apply to, regardless of how
    many labels the original run had."""
    labels = list(base_labels)
    for i, lbl in enumerate(new_labels):
        idx = start_idx + i
        while len(labels) <= idx:
            labels.append("")
        labels[idx] = lbl
    return labels


# ── browser-like page fetch ───────────────────────────────────────────────────

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;"
        "q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "max-age=0",
}

_BLOCKED_CODES = {403, 429, 503}


def _fetch_page(url: str, timeout: int = 12) -> bytes | None:
    """Fetch page with browser headers. Falls back to Playwright on 403/429/503."""
    import requests as _r
    content = None
    try:
        resp = _r.get(url, headers=_BROWSER_HEADERS, timeout=timeout)
        if resp.status_code not in _BLOCKED_CODES:
            return resp.content
        # blocked — fall through to Playwright
        print(f"  [fetch] HTTP {resp.status_code} — trying Playwright: {url[:60]}")
    except Exception as e:
        print(f"  [fetch] requests error ({e}) — trying Playwright: {url[:60]}")

    # Playwright fallback with stealth (pip install playwright playwright-stealth)
    try:
        from playwright.sync_api import sync_playwright as _pw
        with _pw() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(
                user_agent=_BROWSER_HEADERS["User-Agent"],
                locale="en-US",
                timezone_id="America/New_York",
            )
            page = ctx.new_page()
            # apply stealth patches if available
            try:
                from playwright_stealth import stealth_sync
                stealth_sync(page)
            except ImportError:
                pass
            page.goto(url, timeout=20_000, wait_until="domcontentloaded")
            html = page.content()
            browser.close()
        # detect if we still got a block page
        if "Access Denied" in html or "Just a moment" in html or "cf-challenge" in html:
            print(f"  [fetch] Playwright: site still blocking (bot detection)")
            return None
        return html.encode("utf-8")
    except ImportError:
        print("  [fetch] Playwright not installed — pip install playwright && playwright install chromium")
    except Exception as e:
        print(f"  [fetch] Playwright failed: {e}")
    return None


# ── text extraction helpers ───────────────────────────────────────────────────

_DEFAULT_FIX = "top:2000"


def _extract_fix(text: str, spec: str) -> str:
    """Extract text portions per spec: 'top:N', 'mid:N', 'last:N', comma-separated."""
    parts = []
    for item in spec.split(","):
        item = item.strip()
        m = _re.match(r"(top|mid|last):(\d+)", item)
        if not m:
            continue
        where, n = m.group(1), int(m.group(2))
        if where == "top":
            parts.append(text[:n])
        elif where == "last":
            parts.append(text[-n:] if len(text) >= n else text)
        elif where == "mid":
            center = len(text) // 2
            half = n // 2
            start = max(0, center - half)
            parts.append(text[start:start + n])
    result = "\n[...]\n".join(p for p in parts if p.strip())
    return result or text[:2000]


def _scan_compact(chat, text: str, compact_to: int) -> str:
    """Split text into 50%-of-ctx chunks, compact each to compact_to chars."""
    if not text:
        return ""
    chunk_size = max(500, getattr(chat, "num_ctx", 2048) * 2)
    chunks = [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)]
    parts = []
    for chunk in chunks:
        if not chunk.strip():
            continue
        prompt = (
            f"Summarize the following text in {compact_to} characters or less. "
            f"Preserve key facts, numbers, names, and technical details. "
            f"Output ONLY the summary.\n\n{chunk}"
        )
        summary = chat._stream_chat([{"role": "user", "content": prompt}]) or ""
        parts.append(summary.strip()[:compact_to * 2])
    return "\n\n".join(parts)


def _apply_extract(chat, text: str, fix_spec, scan_to) -> str:
    """Apply --scan or --fix to source text. --scan takes priority."""
    if not text:
        return ""
    if scan_to:
        return _scan_compact(chat, text, int(scan_to))
    if fix_spec:
        return _extract_fix(text, fix_spec)
    return _extract_fix(text, _DEFAULT_FIX)


# ── reference tracking ────────────────────────────────────────────────────────

def _refs_path(plan_dir: str) -> str:
    return _os.path.join(plan_dir, "refs.json")


def _load_refs(plan_dir: str) -> list:
    import json as _json
    p = _refs_path(plan_dir)
    if _os.path.isfile(p):
        try:
            return _json.loads(open(p, encoding="utf-8").read())
        except Exception:
            return []
    return []


def _save_ref(plan_dir: str, node_id: str, title: str, url: str):
    import json as _json
    existing = _load_refs(plan_dir)
    existing.append({"node": node_id, "title": title, "url": url})
    open(_refs_path(plan_dir), "w", encoding="utf-8").write(
        _json.dumps(existing, ensure_ascii=False, indent=2)
    )


def _format_refs_block(refs: list) -> str:
    if not refs:
        return ""
    lines = ["\n### References"]
    for i, r in enumerate(refs, 1):
        lines.append(f"{i}. {r.get('title', '—')} — {r.get('url', '')}")
    return "\n".join(lines) + "\n"


# ── RAG research (simargl) ────────────────────────────────────────────────────

def _rag_research(query: str, project_id: str, store_dir: str,
                  fix_spec=None, scan_to=None, chat=None,
                  top_n: int = 5, top_k: int = 10) -> str:
    """Query simargl file index, read files from .simargl_web/, return text."""
    try:
        from simargl.searcher import search as _sim_search, get_chunk_text as _sim_get_chunk
    except ImportError:
        print("  [rag] simargl not installed")
        return ""

    import os as _os2

    simargl_store = _os2.path.join(store_dir, ".simargl")
    # webindex stores files here:
    web_dir = _os2.path.join(store_dir, ".simargl_web", project_id)

    try:
        result = _sim_search(
            query,
            mode="file",
            top_n=top_n,
            project_id=project_id,
            store_dir=simargl_store,
        )
    except Exception as e:
        print(f"  [rag] search error: {e}")
        return ""

    parts = []
    for f in result.get("files", [])[:top_n]:
        raw_path = f.get("path", "")
        score = f.get("score", 0)
        chunk_n = f.get("chunk_n", 0)
        filename = _os2.path.basename(raw_path)

        # try webindex directory first, then project-relative convention, then raw path
        candidates = [
            _os2.path.join(web_dir, filename),
            _os2.path.join(store_dir, project_id, raw_path),  # ~/.vyrii/<project>/<relpath> convention
            raw_path if _os2.path.isabs(raw_path) else None,
        ]

        # extraction (fix_spec/scan_to) needs the whole file to find boundaries;
        # otherwise ground the snippet in the actual matched chunk, not the file's head
        want_full = bool(chat and (fix_spec or scan_to))
        text = ""
        for candidate in candidates:
            if not candidate or not _os2.path.isfile(candidate):
                continue
            try:
                if want_full:
                    text = open(candidate, encoding="utf-8", errors="ignore").read()
                else:
                    text = _sim_get_chunk(candidate, chunk_n, project_id=project_id,
                                          store_dir=simargl_store)
                if text:
                    break
            except Exception:
                continue

        if not text:
            continue

        if want_full:
            text = _apply_extract(chat, text, fix_spec, scan_to)
        else:
            # cap per file so total RAG fits in ~50% of context window
            per_file = max(500, (getattr(chat, "num_ctx", 2048) * 2) // top_n) if chat else 3000
            text = text[:per_file]

        parts.append(f"[RAG {filename}  score:{score:.3f}  chunk:{chunk_n}]\n{text}")

    return "\n\n".join(parts)


# ── web research ──────────────────────────────────────────────────────────────

def _web_research(chat, title: str, root_task: str = "", max_chars: int = 2000,
                  web_n: int = 3, fix_spec=None, scan_to=None,
                  prescan: bool = False,
                  plan_dir: str = "", node_id: str = "", use_ref: bool = False,
                  rag_project: str = None, rag_path: str = None,
                  rw_ratio=None) -> str:
    query = f"{title} {root_task}".strip() if root_task else title

    # ── RAG source ────────────────────────────────────────────────────────────
    _RAG_MIN_CHARS = 300
    rag_ctx = ""
    if rag_project and rag_path:
        rag_ctx = _rag_research(query, rag_project, rag_path,
                                fix_spec=fix_spec, scan_to=scan_to, chat=chat)
        if rag_ctx:
            print(f"  [rag] {len(rag_ctx)} chars from {rag_project}")

    # --rw not set → RAG wins if ≥300 chars (old behavior)
    if rw_ratio is None:
        if rag_ctx and len(rag_ctx) >= _RAG_MIN_CHARS:
            return f"[RAG: {rag_project}]\n{rag_ctx}"

    # ── DDG web search ────────────────────────────────────────────────────────
    # skipped if rw_ratio==10 (100% RAG) or no web needed
    web_parts = []
    if rw_ratio is None or rw_ratio < 10:
        try:
            results = chat._web_ddg_search(query)
        except Exception:
            results = []
        if results:
            web_parts = [f"[search: {query}]"]
            for i, (t, url, snippet) in enumerate(results[:web_n + 2], 1):
                web_parts.append(f"[{i}] {t}\n{url}\n{snippet or ''}")
            fetched = 0
            for t, url, _ in results:
                if fetched >= web_n:
                    break
                if not url.startswith("http"):
                    continue
                try:
                    page_bytes = _fetch_page(url)
                    if not page_bytes:
                        continue
                    raw = chat._web_strip_html(page_bytes)
                    if prescan:
                        prescan_prompt = (
                            f'Does this text address "{title}" in the context of "{root_task}"? '
                            f"Reply YES or NO only.\n\n{raw[:1000]}"
                        )
                        verdict = chat._stream_chat([{"role": "user", "content": prescan_prompt}]) or ""
                        if not verdict.strip().upper().startswith("YES"):
                            print(f"  [prescan] skip: {url}")
                            continue
                    page = _apply_extract(chat, raw, fix_spec, scan_to)
                    web_parts.append(f"\n[PAGE from {url}]\n{page}")
                    if use_ref and plan_dir and node_id:
                        _save_ref(plan_dir, node_id, t, url)
                    fetched += 1
                except Exception:
                    continue

    # ── mix RAG + web by budget ───────────────────────────────────────────────
    if rw_ratio is not None:
        total = max(1000, getattr(chat, "num_ctx", 2048) * 2)
        rag_pct = min(1.0, max(0.0, rw_ratio / 10))
        rag_budget = int(total * rag_pct)
        web_budget = total - rag_budget
        parts = []
        if rag_ctx and rag_budget > 0:
            parts.append(f"[RAG: {rag_project}]\n{rag_ctx[:rag_budget]}")
        if web_parts and web_budget > 0:
            web_text = "\n\n".join(web_parts)
            parts.append(f"[WEB]\n{web_text[:web_budget]}")
        return "\n\n".join(parts)

    # rw_ratio is None and RAG was insufficient → return web only
    if not web_parts:
        return rag_ctx
    return "\n\n".join(web_parts)


# ── LLM call ──────────────────────────────────────────────────────────────────

def _extract_parent_section(plan_dir: str, node_id: str, max_chars: int) -> str:
    """Extract the specific section from parent file that this node expands."""
    parts = node_id.split(".")
    if len(parts) < 2:
        # top-level: extract from index.md
        parent_file = _os.path.join(plan_dir, "index.md")
        sec_num = int(parts[0])
    else:
        parent_id   = ".".join(parts[:-1])
        sec_num     = int(parts[-1])
        parent_file = _os.path.join(plan_dir, f"item_{parent_id}.md")

    if not _os.path.isfile(parent_file):
        return ""

    lines = open(parent_file, encoding="utf-8").readlines()
    sec_re = _re.compile(r'^#{1,4}\s+(\d+)[.)]\s+')
    start = end = None
    for i, line in enumerate(lines):
        m = sec_re.match(line)
        if m:
            if int(m.group(1)) == sec_num and start is None:
                start = i
            elif start is not None:
                end = i
                break
    if start is None:
        return ""
    # the parent's own QUESTIONS (--question) are not the child's to repeat
    section = _ag.strip_questions("".join(lines[start: end]))
    if max_chars > 0:
        section = section[:max_chars]
    return section.strip()


class _StopGeneration(Exception):
    pass


def _on_interrupt(label: str) -> str:
    """Called when an LLM call is interrupted (Ctrl+C) or fails (empty reply /
    network error / timeout) -- chat._stream_chat collapses both to a falsy
    result (None for Ctrl+C, "" for everything else), so both get the same
    retry choice. Returns 'retry:<hint>' (hint may be empty), 'skip', or 'quit'.

    No interactive terminal (headless/scripted run, e.g. -p or a flow driven
    programmatically with auto=True) -- stdin may be open but never written
    to, which blocks on input() rather than raising EOFError. Check isatty()
    up front and skip the node instead of prompting or hanging."""
    import sys as _sys
    if not _sys.stdin.isatty():
        print(f'\n  [{label}] interrupted/failed -- no interactive terminal, skipping')
        return 'skip'
    try:
        ans = input(f'\n  [{label}] interrupted/failed — retry? [Y/n/q]: ').strip().lower()
    except (EOFError, KeyboardInterrupt):
        print('[deepagent_tree] stopped')
        return 'quit'
    if ans.startswith('q'):
        print('[deepagent_tree] stopped')
        return 'quit'
    if ans.startswith('n'):
        print(f'  [skip] {label}')
        return 'skip'
    try:
        hint = input('  comment (optional, guides the retry): ').strip()
    except (EOFError, KeyboardInterrupt):
        hint = ''
    print(f'  [retry] {label}' + (f' with: {hint}' if hint else '...'))
    return f'retry:{hint}'


def _generate(chat, title: str, root_task: str, web_ctx: str = "",
              focus: str = "", aspects: list = None, parent_ctx: str = "",
              chat_ctx: str = "", label: str = "", extra_ctx: str = "",
              noblock: bool = False) -> str:
    prompt = _build_prompt(title, root_task, web_ctx, focus, aspects or [], parent_ctx, chat_ctx, extra_ctx)
    msgs = [
        {"role": "system", "content": "You are a research writer. Follow output format strictly."},
        {"role": "user", "content": prompt},
    ]
    block_retried = False
    while True:
        result = chat._stream_chat(msgs) or ""
        if result:
            if not noblock:
                bare = _bare_heading_titles(result)
                if bare and not block_retried:
                    block_retried = True
                    msgs[-1] = {"role": "user", "content": prompt +
                        "\n\nYour previous answer left these sub-part(s) with no "
                        f"explaining sentence under their heading: {'; '.join(bare)}. "
                        "Rule 6 (NO BARE HEADINGS) requires exactly one concrete "
                        "sentence under every heading -- rewrite the FULL response "
                        "with that fixed, not just those sub-parts."}
                    continue
                if bare:
                    print(f"  [{label or title}] WARNING: still has bare heading(s) "
                          f"after retry -- kept anyway, needs manual review: {', '.join(bare)}")
            return result
        action = _on_interrupt(label or title)
        if action == 'quit':
            raise _StopGeneration()
        if action == 'skip':
            return ""
        hint = action.split(':', 1)[1]
        if hint:
            msgs[-1] = {"role": "user", "content": prompt + f"\n\nAdditional instruction: {hint}"}


# ── interactive review gate (--review) ───────────────────────────────────────
# Runs AFTER a node has already been generated and written successfully -- a
# different trigger point than _on_interrupt (which only fires on a *failed*
# chat._stream_chat call). review_state is one dict, created once per run in
# run(), threaded through _expand's existing live_index-style parameter and
# mutated in place: {"mode": "ask"|"branch"|"all", "branch_depth": int|None}.

def _review_report(node_id: str, match) -> None:
    if match is not None:
        matched_id, score = match
        print(f"  [radogast] {node_id}: overlaps {matched_id} (similarity {score:.2f})")
    else:
        print(f"  [radogast] {node_id}: clean")


def _review_prompt() -> str:
    import sys as _sys
    if not _sys.stdin.isatty():
        print("  [review] no interactive terminal -- auto-continuing")
        return 'y'
    while True:
        ans = input("  Continue? [y]es [n]o [b]ranch [a]ll: ").strip().lower()
        if ans in ("y", "n", "b", "a", ""):
            return ans or 'y'
        print("  please enter y, n, b, or a")


def _review_feedback_regen(chat, node_id, title, root_task, web_ctx, focus, aspects,
                           parent_ctx, chat_ctx, extra_ctx, filepath):
    """[n]o path: ask for free-text feedback, fold it into the prompt, and
    regenerate this node in place -- reuses the dedup-retry block's shape
    (hint folded into extra_ctx, re-call _generate, rewrite filepath), not
    _on_interrupt's call site, which is unreachable from here."""
    try:
        feedback = input("  what should change? ").strip()
    except (EOFError, KeyboardInterrupt):
        feedback = ""
    if not feedback:
        print("  [review] no feedback given -- keeping as-is")
        return None
    note = f"Additional instruction: {feedback}"
    extra_ctx2 = (extra_ctx + "\n\n" + note) if extra_ctx else note
    content = _generate(chat, title, root_task, web_ctx, focus, aspects, parent_ctx, chat_ctx,
                        label=node_id, extra_ctx=extra_ctx2)
    if not content:
        print("  [review] regeneration produced nothing -- keeping previous content")
        return None
    content = _ag.record(_ag.dir_for(_os.path.dirname(filepath)), node_id, content)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(f"# {title}\n\n{content}")
    print(f"  -> {_os.path.basename(filepath)} regenerated ({len(content)} chars)")
    return content


def _run_review_gate(chat, review_state, node_id, depth, title, root_task, web_ctx, focus,
                     aspects, parent_ctx, chat_ctx, extra_ctx, filepath, live_index,
                     match, needs_manual_review):
    """Post-node --review gate. Mutates review_state in place."""
    while True:
        skip_prompt = review_state["mode"] == "all"
        if review_state["mode"] == "branch":
            if depth > review_state["branch_depth"]:
                skip_prompt = True
            else:
                review_state["mode"] = "ask"
                review_state["branch_depth"] = None

        if needs_manual_review:
            # safety override: an unresolved radogast flag always forces the
            # prompt back up, even mid-branch/all-trust.
            skip_prompt = False
            review_state["mode"] = "ask"
            review_state["branch_depth"] = None

        _review_report(node_id, match)
        if skip_prompt:
            print(f"  [review] auto-continuing ({review_state['mode']})")
            return

        ans = _review_prompt()
        if ans == 'y':
            return
        if ans == 'b':
            review_state["mode"] = "branch"
            review_state["branch_depth"] = depth
            return
        if ans == 'a':
            review_state["mode"] = "all"
            return

        # ans == 'n' -- regenerate with feedback, then re-run this gate on
        # the fresh content so a bad regeneration can be rejected again.
        new_content = _review_feedback_regen(chat, node_id, title, root_task, web_ctx, focus,
                                             aspects, parent_ctx, chat_ctx, extra_ctx, filepath)
        if new_content is None:
            continue
        match = live_index.check(node_id, new_content) if live_index is not None else None
        needs_manual_review = False


# ── recursive expand ──────────────────────────────────────────────────────────

def _expand(chat, node_id: str, title: str, root_task: str,
            plan_dir: str, depth: int, max_depth: int, use_web: bool,
            plan_labels: list, aspects: list, stats: dict,
            max_parent_ctx: int = 500, chat_ctx: str = "", cfg: dict = None,
            live_index=None, review_state=None):
    if depth > max_depth:
        return

    filepath = _item_path(plan_dir, node_id)
    indent = "  " * (depth - 1)
    focus = plan_labels[depth - 1] if depth - 1 < len(plan_labels) else ""

    if _os.path.isfile(filepath):
        print(f"{indent}[skip] {node_id} — already exists")
        content = open(filepath, encoding="utf-8").read()
    else:
        display = title[:60] + ("..." if len(title) > 60 else "")
        print(f"\n{indent}[gen] {node_id}: {display}" + (f"  [{focus}]" if focus else ""))

        web_ctx = ""
        if use_web or (cfg or {}).get("rag_project"):
            print(f"{indent}  [web] {title}")
            _cfg = cfg or {}
            web_ctx = _web_research(
                chat, title, root_task,
                web_n=_cfg.get("web_n", 3),
                fix_spec=_cfg.get("fix_spec"),
                scan_to=_cfg.get("scan_to"),
                prescan=_cfg.get("prescan", False),
                plan_dir=plan_dir if _cfg.get("use_ref") else "",
                node_id=node_id if _cfg.get("use_ref") else "",
                use_ref=_cfg.get("use_ref", False),
                rag_project=_cfg.get("rag_project"),
                rag_path=_cfg.get("rag_path"),
                rw_ratio=_cfg.get("rw_ratio"),
            )
            if web_ctx:
                print(f"{indent}  [web] {len(web_ctx)} chars")

        parent_ctx = _extract_parent_section(plan_dir, node_id, max_parent_ctx)
        if parent_ctx:
            print(f"{indent}  [parent ctx] {len(parent_ctx)} chars")

        _cfg = cfg or {}
        extra_parts = []
        if not _cfg.get("noposition"):
            extra_parts.append(_build_position_line(plan_dir, node_id, depth, max_depth))
        if _cfg.get("finalize") and depth == max_depth:
            extra_parts.append(_cfg["finalize"])
        extra_ctx = "\n\n".join(extra_parts)

        content = _generate(chat, title, root_task, web_ctx, focus, aspects, parent_ctx, chat_ctx,
                            label=node_id, extra_ctx=extra_ctx, noblock=_cfg.get("noblock", False))
        if not content:
            print(f"{indent}  [skip] empty reply")
            return

        match = None
        needs_manual_review = False
        if live_index is not None:
            match = live_index.check(node_id, content)
            if match:
                matched_id, score = match
                print(f"{indent}  [dedup] {node_id} overlaps {matched_id} "
                      f"({score:.2f}) -- regenerating")
                snippet = _dedup_context(plan_dir, matched_id, content)
                dedup_note = (
                    f"Note: your draft overlaps heavily (similarity {score:.2f}) with "
                    f"section {matched_id}, already written:\n\n---\n{snippet}\n---\n\n"
                    "Do not redefine what's already established there. Reference it "
                    f"explicitly (e.g. 'uses the X defined in §{matched_id}') and cover "
                    "only what is specific to this section's own position in the plan. "
                    "If, after removing the overlap, there is genuinely nothing new to "
                    "say, state that explicitly instead of padding."
                )
                extra_ctx2 = (extra_ctx + "\n\n" + dedup_note) if extra_ctx else dedup_note
                content2 = _generate(chat, title, root_task, web_ctx, focus, aspects, parent_ctx, chat_ctx,
                                     label=node_id, extra_ctx=extra_ctx2, noblock=_cfg.get("noblock", False))
                if content2:
                    content = content2
                    match = live_index.check(node_id, content)
                    if match:
                        print(f"{indent}  [dedup] {node_id}: still close to {matched_id} "
                              f"after retry -- kept, needs manual review")
                        needs_manual_review = True
            live_index.add(node_id, content)

        content = _ag.record(_ag.dir_for(_os.path.dirname(filepath)), node_id, content)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(f"# {title}\n\n{content}")
        stats["files"] += 1
        print(f"{indent}  -> {_os.path.basename(filepath)} ({len(content)} chars)")

        if review_state is not None:
            _run_review_gate(chat, review_state, node_id, depth, title, root_task, web_ctx,
                             focus, aspects, parent_ctx, chat_ctx, extra_ctx, filepath,
                             live_index, match, needs_manual_review)
            content = open(filepath, encoding="utf-8").read()
            content = content.split("\n\n", 1)[1] if "\n\n" in content else content

    if depth < max_depth:
        sections = _parse_sections(content)
        if not sections:
            print(f"{indent}  [leaf] no ## N. sections found — stopping branch")
            return
        for i, child_title in enumerate(sections, 1):
            _expand(chat, f"{node_id}.{i}", child_title, root_task,
                    plan_dir, depth + 1, max_depth, use_web, plan_labels, aspects, stats,
                    max_parent_ctx, chat_ctx, cfg, live_index, review_state)


# ── compose flat ─────────────────────────────────────────────────────────────

def _shift_headings(text: str, shift: int) -> str:
    result = []
    for line in text.splitlines():
        m = _re.match(r'^(#{1,6})([ \t].*|$)', line)
        if m:
            new_level = min(len(m.group(1)) + shift, 6)
            line = '#' * new_level + m.group(2)
        result.append(line)
    return "\n".join(result)


def _split_sections(text: str) -> tuple:
    """Split file body into (preamble, [(sec_num, heading_line, body_text), ...]).

    Mirrors the fix in _parse_sections: the model's first real section often
    has no leading number ("## Overview" instead of "## 1. Overview") even
    though the prompt asks for "## 1. Title" — without a fallback that
    section's body silently folds into the discarded preamble instead of
    becoming sections[0]. Confirmed against real generated trees (AnimalAlert
    plan5). Callers pass `text` with the node's own "# {title}" line already
    stripped (see _compose_node), so — unlike _parse_sections — there's no
    risk of that title line being mistaken for an unnumbered first section
    here; no single-# guard is needed.
    """
    sec_re   = _re.compile(r'^#{1,4}\s+(\d+)[.)]\s+', _re.MULTILINE)
    unnum_re = _re.compile(r'^#{1,4}\s+\S')
    lines  = text.splitlines(keepends=True)
    preamble_lines = []
    sections = []
    current_num  = None
    current_head = ""
    current_body = []

    for line in lines:
        m = sec_re.match(line)
        if m:
            if current_num is not None:
                sections.append((current_num, current_head, "".join(current_body)))
            current_num  = int(m.group(1))
            current_head = line
            current_body = []
            continue
        if current_num is None and not sections and unnum_re.match(line):
            # first heading found has no number — treat as implicit section 1
            current_num  = 1
            current_head = line
            current_body = []
            continue
        if current_num is None:
            preamble_lines.append(line)
        else:
            current_body.append(line)

    if current_num is not None:
        sections.append((current_num, current_head, "".join(current_body)))

    return "".join(preamble_lines), sections


# ── parallel worker call ──────────────────────────────────────────────────────

_INTERNAL_PARAMS = {"timeout", "num_ctx", "think_exclude", "ask_limit",
                    "ask_show", "run_timeout", "log", "keep_alive"}

def _generate_worker(host: str, model: str, prompt: str,
                     num_ctx: int, params: dict, system: str = None) -> str:
    """Direct HTTP POST to a specific Ollama worker (stream=False, thread-safe).
    `system` lets other flows (e.g. deepagent_spec) reuse this same HTTP-call
    function with their own system prompt instead of forking a duplicate;
    defaults to deepagent_tree's own research-writer prompt, unchanged for
    existing callers."""
    import requests as _r
    msgs = [
        {"role": "system", "content": system or "You are a research writer. Follow output format strictly."},
        {"role": "user",   "content": prompt},
    ]
    opts = {"num_ctx": num_ctx}
    opts.update({k: v for k, v in params.items() if k not in _INTERNAL_PARAMS})
    base = host if host.startswith("http") else f"http://{host}"
    body = {"model": model, "messages": msgs, "stream": False, "options": opts}
    keep_alive = params.get("keep_alive")
    if keep_alive is not None:
        body["keep_alive"] = keep_alive
    try:
        resp = _r.post(f"{base}/api/chat", json=body, timeout=300)
        resp.raise_for_status()
        return resp.json().get("message", {}).get("content", "") or ""
    except Exception as e:
        print(f"  [worker {host}] error: {e}")
        return ""


def _serialize_ctx(messages: list, n: int) -> str:
    """Serialize last N user/assistant messages as readable text block."""
    if not messages or n == 0:
        return ""
    recent = [m for m in messages if m.get("role") in ("user", "assistant")][-n:]
    if not recent:
        return ""
    lines = ["[Conversation context — use these details in your analysis]"]
    for m in recent:
        role = "User" if m["role"] == "user" else "Assistant"
        text = m.get("content", "")[:800]   # cap each message
        lines.append(f"{role}: {text}")
    return "\n".join(lines) + "\n"


def _build_prompt(title: str, root_task: str, web_ctx: str,
                  focus: str, aspects: list, parent_ctx: str,
                  chat_ctx: str = "", extra_ctx: str = "") -> str:
    focus_line    = f"Focus perspective: {focus}\n" if focus else ""
    aspects_block = ("\nCover these aspects:\n" + "\n".join(f"- {a}" for a in aspects) + "\n") if aspects else ""
    ctx_block     = f"\n{chat_ctx}" if chat_ctx else ""
    parent_block  = f"\nParent section context:\n{parent_ctx}\n" if parent_ctx else ""
    trailer_block = f"\n{extra_ctx}\n" if extra_ctx else ""
    if web_ctx:
        return _PROMPT_WEB.format(title=title, root_task=root_task,
                                  focus_line=focus_line, aspects_block=aspects_block,
                                  ctx_block=ctx_block,
                                  web_context=web_ctx) + parent_block + trailer_block + _ag.block_plan(title + " " + parent_ctx, root_task)
    return _PROMPT.format(title=title, root_task=root_task,
                          focus_line=focus_line, aspects_block=aspects_block,
                          ctx_block=ctx_block) + parent_block + trailer_block + _ag.block_plan(title + " " + parent_ctx, root_task)


# ── BFS parallel expansion ────────────────────────────────────────────────────

def _expand_bfs(chat, root_sections: list, root_task: str, plan_dir: str,
                max_depth: int, use_web: bool, plan_labels: list, aspects: list,
                max_parent_ctx: int, workers: list, stats: dict, chat_ctx: str = "",
                cfg: dict = None):
    """BFS level-by-level: generate all nodes at same depth in parallel."""
    from concurrent.futures import ThreadPoolExecutor, as_completed as _as_completed

    # queue: list of (node_id, title, depth)
    queue = [(str(i + 1), t, 1) for i, t in enumerate(root_sections)]

    while queue:
        level_nodes = queue
        queue = []
        depth = level_nodes[0][2]
        focus = plan_labels[depth - 1] if depth - 1 < len(plan_labels) else ""
        n_workers = len(workers) if workers else 1
        print(f"\n[deepagent_tree] level {depth}  nodes={len(level_nodes)}  workers={n_workers}")

        def _one_node(args):
            node_id, title, d = args
            filepath = _item_path(plan_dir, node_id)
            if _os.path.isfile(filepath):
                content = open(filepath, encoding="utf-8").read()
                return node_id, title, d, content, True   # skipped

            _cfg = cfg or {}
            web_ctx    = _web_research(
                chat, title, root_task,
                web_n=_cfg.get("web_n", 3),
                fix_spec=_cfg.get("fix_spec"),
                scan_to=_cfg.get("scan_to"),
                prescan=_cfg.get("prescan", False),
                plan_dir=plan_dir if _cfg.get("use_ref") else "",
                node_id=node_id if _cfg.get("use_ref") else "",
                use_ref=_cfg.get("use_ref", False),
                rag_project=_cfg.get("rag_project"),
                rag_path=_cfg.get("rag_path"),
            ) if (use_web or _cfg.get("rag_project")) else ""
            parent_ctx = _extract_parent_section(plan_dir, node_id, max_parent_ctx)

            extra_parts = []
            if not _cfg.get("noposition"):
                extra_parts.append(_build_position_line(plan_dir, node_id, d, max_depth))
            if _cfg.get("finalize") and d == max_depth:
                extra_parts.append(_cfg["finalize"])
            extra_ctx = "\n\n".join(extra_parts)
            noblock = _cfg.get("noblock", False)

            prompt = _build_prompt(title, root_task, web_ctx, focus, aspects, parent_ctx, chat_ctx, extra_ctx)

            # pick worker round-robin by position in level
            idx = [n[0] for n in level_nodes].index(node_id)
            if workers:
                host, model, _ = workers[idx % len(workers)]
                display_worker = f"{host}/{model}"
                content = _generate_worker(host, model, prompt, chat.num_ctx, chat.params)
                # _generate_worker has no retry loop of its own (raw HTTP call) --
                # bare-heading check/retry done manually here, same "retry once,
                # then warn" convention as _generate's own internal handling.
                if content and not noblock:
                    bare = _bare_heading_titles(content)
                    if bare:
                        retry_prompt = prompt + (
                            "\n\nYour previous answer left these sub-part(s) with no "
                            f"explaining sentence under their heading: {'; '.join(bare)}. "
                            "Rule 6 (NO BARE HEADINGS) requires exactly one concrete "
                            "sentence under every heading -- rewrite the FULL response "
                            "with that fixed, not just those sub-parts.")
                        retried = _generate_worker(host, model, retry_prompt, chat.num_ctx, chat.params)
                        if retried:
                            content = retried
                            still_bare = _bare_heading_titles(content)
                            if still_bare:
                                print(f"  [{node_id}] WARNING: still has bare heading(s) "
                                      f"after retry -- kept anyway, needs manual review: "
                                      f"{', '.join(still_bare)}")
            else:
                content = _generate(chat, title, root_task, web_ctx, focus, aspects, parent_ctx, chat_ctx,
                                    label=node_id, extra_ctx=extra_ctx, noblock=noblock)
                display_worker = "local"

            return node_id, title, d, content, False

        results = []
        total = len(level_nodes)
        done = 0
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            futs = {pool.submit(_one_node, node): node for node in level_nodes}
            for fut in _as_completed(futs):
                r = fut.result()
                results.append(r)
                done += 1
                node_id, title, d, content, skipped = r
                print(f"  [{done}/{total}] node {node_id} done")
                if not content:
                    print(f"  [skip] {node_id} — empty")
                elif not skipped:
                    filepath = _item_path(plan_dir, node_id)
                    content = _ag.record(_ag.dir_for(_os.path.dirname(filepath)), node_id, content)
                    with open(filepath, "w", encoding="utf-8") as f:
                        f.write(f"# {title}\n\n{content}")
                    stats["files"] += 1
                    label = title[:50] + ("..." if len(title) > 50 else "")
                    print(f"  {node_id}: {label} ({len(content)} chars)")

        # sort for deterministic child queue ordering
        results.sort(key=lambda x: tuple(int(p) for p in x[0].split(".")))

        for node_id, title, d, content, skipped in results:
            if content and d < max_depth:
                sections = _parse_sections(content)
                for i, child_title in enumerate(sections, 1):
                    queue.append((f"{node_id}.{i}", child_title, d + 1))


# ── compose helpers ───────────────────────────────────────────────────────────

def _compose_node(plan_dir: str, all_ids: set, nid: str,
                  depth: int, out: list, write_heading: bool = True,
                  refs_by_node: dict = None, ref_mode: str = ""):
    """Depth-first: write file header, then for each section write content + recurse."""
    fpath = _os.path.join(plan_dir, f"item_{nid}.md")
    if not _os.path.isfile(fpath):
        return
    raw   = open(fpath, encoding="utf-8").read()
    rlines = raw.splitlines()
    title  = rlines[0].lstrip("#").strip() if rlines else nid
    body   = "\n".join(rlines[1:])

    if write_heading:
        heading = "#" * min(depth + 1, 6)
        out.append(f"\n{heading} {nid}. {title}\n")

    preamble, sections = _split_sections(body)
    sec_heading_level = "#" * min(depth + 2, 6)  # one deeper than file heading

    if preamble.strip():
        out.append(_shift_headings(preamble, depth) + "\n")

    # insert refs for THIS node immediately after its own prose, before children
    if ref_mode == "all" and refs_by_node and nid in refs_by_node:
        out.append(_format_refs_block(refs_by_node[nid]))

    for sec_num, sec_head, sec_body in sections:
        # replace original "## N. Title" with hierarchical "### nid.N. Title"
        hier_id = f"{nid}.{sec_num}"
        title_m = _re.match(r'^#{1,6}\s+\d+[.)]\s*(.*)', sec_head.rstrip())
        sec_title = title_m.group(1) if title_m else sec_head.strip().lstrip("#").strip()
        out.append(f"{sec_heading_level} {hier_id}. {sec_title}\n")
        if sec_body.strip():
            out.append(_shift_headings(sec_body, depth + 1) + "\n")
        child_nid = f"{nid}.{sec_num}"
        if child_nid in all_ids:
            _compose_node(plan_dir, all_ids, child_nid, depth + 1, out,
                          write_heading=False, refs_by_node=refs_by_node, ref_mode=ref_mode)


def _anchor(nid: str) -> str:
    return "s" + nid.replace(".", "-")


def _compose_html_plain(plan_dir: str, output_file: str, with_toc: bool = False):
    """Single HTML file — flat compose converted to HTML, optionally with anchor TOC."""
    md_tmp = output_file.replace(".html", "_tmp.md")
    _compose(plan_dir, md_tmp)
    try:
        md_text = open(md_tmp, encoding="utf-8").read()
    except OSError as e:
        print(f"[deepagent_tree] {e}"); return
    _os.remove(md_tmp)

    index_path = _os.path.join(plan_dir, "index.md")
    title = "Composed Document"
    if _os.path.isfile(index_path):
        first = open(index_path, encoding="utf-8").readline()
        title = first.lstrip("#").strip() or title

    all_ids = _collect_node_ids(plan_dir)

    if with_toc:
        # inject anchor markers before each hierarchical heading in the md
        # headings look like: "## 1. Title", "### 1.2. Title", "#### 1.2.3. Title"
        # we insert <a id="s1-2-3"></a> before them
        def _add_anchor(m):
            hashes, rest_of_line = m.group(1), m.group(2)
            # extract nid from "N. " or "N.M. " pattern
            nid_m = _re.match(r'\s*([\d.]+)[.)]\s+', rest_of_line)
            if nid_m:
                nid = nid_m.group(1).rstrip('.')
                return f'<a id="{_anchor(nid)}"></a>\n{hashes}{rest_of_line}'
            return m.group(0)
        md_text = _re.sub(r'^(#{2,6})([ \t]+[\d].+)$', _add_anchor, md_text, flags=_re.M)

    html_body = _md_to_html(md_text, title)

    if with_toc:
        files_sorted = sorted(all_ids, key=lambda x: tuple(int(p) for p in x.split(".")))
        toc_lines = ["<nav id='toc'><h2>Contents</h2><ul>"]
        prev_depth = 0
        for nid in files_sorted:
            depth  = nid.count(".")
            t      = _read_file_title(plan_dir, nid)
            indent = "&nbsp;" * (depth * 4)
            link   = f'<a href="#{_anchor(nid)}">{nid}. {t}</a>'
            toc_lines.append(f"<li>{indent}{link}</li>")
        toc_lines.append("</ul></nav>")
        toc_html = "\n".join(toc_lines)

        # inject TOC after <body> tag
        html_body = html_body.replace("<body>", f"<body>\n{toc_html}\n<hr>", 1)
        # inject TOC style
        toc_style = ("nav#toc{background:#f6f8fa;padding:1em 1.5em;margin-bottom:2em;"
                     "border-radius:6px}nav#toc ul{list-style:none;padding:0;margin:0}"
                     "nav#toc li{margin:3px 0;line-height:1.5}")
        html_body = html_body.replace("</style>", f"{toc_style}</style>", 1)

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(html_body)
    print(f"[deepagent_tree] html_plain -> {output_file}")


def _compose(plan_dir: str, output_file: str, ref_mode: str = ""):
    all_ids = _collect_node_ids(plan_dir)
    top     = sorted([i for i in all_ids if "." not in i], key=int)
    out     = []

    index_path = _os.path.join(plan_dir, "index.md")
    if _os.path.isfile(index_path):
        raw = open(index_path, encoding="utf-8").read()
        title = raw.splitlines()[0] if raw else ""
        out.append(title + "\n")

    # build refs_by_node index if needed
    refs_by_node = None
    if ref_mode in ("all", "distinct"):
        all_refs = _load_refs(plan_dir)
        refs_by_node = {}
        for r in all_refs:
            nid = r.get("node", "")
            refs_by_node.setdefault(nid, []).append(r)

    for nid in top:
        _compose_node(plan_dir, all_ids, nid, depth=1, out=out,
                      refs_by_node=refs_by_node, ref_mode=ref_mode)

    # distinct: global deduplicated bibliography at the end
    if ref_mode == "distinct" and refs_by_node:
        seen_urls = set()
        unique = []
        all_refs = _load_refs(plan_dir)
        for r in all_refs:
            url = r.get("url", "")
            if url and url not in seen_urls:
                seen_urls.add(url)
                unique.append(r)
        if unique:
            lines = ["\n## References"]
            for i, r in enumerate(unique, 1):
                lines.append(f"{i}. {r.get('title', '—')} — {r.get('url', '')}")
            out.append("\n".join(lines) + "\n")

    with open(output_file, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print(f"[deepagent_tree] composed {len(all_ids)} files -> {output_file}")


# ── compose hypertext (linked / html) ────────────────────────────────────────

def _read_file_title(plan_dir: str, nid: str) -> str:
    """Read first line of item_N.md and return title text."""
    fpath = _os.path.join(plan_dir, f"item_{nid}.md")
    try:
        with open(fpath, encoding="utf-8") as f:
            return f.readline().lstrip("#").strip()
    except OSError:
        return nid


def _extract_plan(plan_dir: str, all_ids: set) -> str:
    """Build a hierarchical outline: N.M.K. Title per line."""
    files = sorted(all_ids, key=lambda x: tuple(int(p) for p in x.split(".")))
    lines = []
    index_path = _os.path.join(plan_dir, "index.md")
    if _os.path.isfile(index_path):
        with open(index_path, encoding="utf-8") as f:
            root_title = f.readline().lstrip("#").strip()
        lines.append(root_title)
        lines.append("")
    for nid in files:
        depth  = nid.count(".")          # 0 for "1", 1 for "1.2", etc.
        indent = "  " * depth
        title  = _read_file_title(plan_dir, nid)
        lines.append(f"{indent}{nid}. {title}")
    return "\n".join(lines)


def _collect_node_ids(plan_dir: str) -> set:
    ids = set()
    for fname in _os.listdir(plan_dir):
        m = _re.match(r'^item_([\d.]+)\.md$', fname)
        if m:
            ids.add(m.group(1))
    return ids


def _child_ids(node_id: str, all_ids: set) -> list:
    """Return direct children of node_id, sorted."""
    prefix = node_id + "."
    depth  = node_id.count(".") + 2   # children have one more dot
    kids   = [i for i in all_ids
              if i.startswith(prefix) and i.count(".") == depth - 1]
    return sorted(kids, key=lambda x: tuple(int(p) for p in x.split(".")))


def _descendant_ids(node_id: str, all_ids: set) -> set:
    """node_id itself plus every id below it in the tree -- a plain prefix
    filter works because ids are dot-joined integers, so no need to walk
    _child_ids() level by level."""
    return {i for i in all_ids if i == node_id or i.startswith(node_id + ".")}


def _top_level_ids(all_ids: set) -> list:
    return sorted([i for i in all_ids if "." not in i], key=int)


def _inject_links(content: str, node_id: str, all_ids: set, ext: str,
                  plan_dir: str = "", show_title: bool = False) -> str:
    """After each ## N. section block insert links to child files that exist."""
    lines   = content.splitlines(keepends=True)
    result  = []
    sec_num = None

    def _link_label(nid: str) -> str:
        if show_title and plan_dir:
            t = _read_file_title(plan_dir, nid)
            return f"{nid} {t}"
        return nid

    def child_links_block(parent_nid: str, sec_n: int) -> str:
        child_nid = f"{parent_nid}.{sec_n}" if parent_nid else str(sec_n)
        kids = _child_ids(child_nid, all_ids)
        if not kids:
            direct = str(sec_n) if not parent_nid else child_nid
            if direct in all_ids:
                fname = f"item_{direct}{ext}"
                return f"\n- → [{_link_label(direct)}]({fname})\n"
            return ""
        lines = [f"- → [{_link_label(k)}](item_{k}{ext})" for k in kids]
        return "\n" + "\n".join(lines) + "\n"

    i = 0
    while i < len(lines):
        m = _re.match(r'^(#{1,4})\s+(\d+)[.)]\s+', lines[i])
        if m:
            # close previous section with links
            if sec_num is not None:
                lnk = child_links_block(node_id, sec_num)
                if lnk:
                    result.append(lnk)
            sec_num = int(m.group(2))
        result.append(lines[i])
        i += 1

    # close last section
    if sec_num is not None:
        lnk = child_links_block(node_id, sec_num)
        if lnk:
            result.append(lnk)

    return "".join(result)


def _md_to_html(md_text: str, title: str) -> str:
    try:
        import markdown as _md
        body = _md.markdown(md_text, extensions=["fenced_code", "tables"])
    except ImportError:
        # minimal fallback — headings + paragraphs + links
        body = md_text
        body = _re.sub(r'^#{6}\s+(.+)$', r'<h6>\1</h6>', body, flags=_re.M)
        body = _re.sub(r'^#{5}\s+(.+)$', r'<h5>\1</h5>', body, flags=_re.M)
        body = _re.sub(r'^#{4}\s+(.+)$', r'<h4>\1</h4>', body, flags=_re.M)
        body = _re.sub(r'^#{3}\s+(.+)$', r'<h3>\1</h3>', body, flags=_re.M)
        body = _re.sub(r'^#{2}\s+(.+)$', r'<h2>\1</h2>', body, flags=_re.M)
        body = _re.sub(r'^#{1}\s+(.+)$',  r'<h1>\1</h1>', body, flags=_re.M)
        body = _re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', body)
        body = _re.sub(r'\*(.+?)\*',     r'<em>\1</em>', body)
        body = _re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', body)
        body = _re.sub(r'^> (.+)$', r'<blockquote>\1</blockquote>', body, flags=_re.M)
        # unordered lists: consecutive "- item" lines → <ul><li>
        def _ul(m):
            items = _re.findall(r'^- (.+)$', m.group(0), _re.M)
            return "<ul>\n" + "\n".join(f"<li>{i}</li>" for i in items) + "\n</ul>"
        body = _re.sub(r'(?:^- .+\n?)+', _ul, body, flags=_re.M)
        paras = _re.split(r'\n{2,}', body.strip())
        body  = "\n".join(
            p if _re.match(r'^<[h1-6]|<block|<ul', p) else f"<p>{p}</p>"
            for p in paras
        )
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<title>{title}</title>"
            f"<style>body{{font-family:sans-serif;max-width:860px;margin:2em auto;padding:0 1em}}"
            f"a{{color:#0366d6}}blockquote{{border-left:3px solid #ccc;padding-left:1em;color:#555}}"
            f"ul{{list-style:none;padding-left:0}}li{{margin:4px 0}}"
            f"pre{{background:#f6f8fa;padding:1em;overflow:auto}}</style></head>"
            f"<body>{body}</body></html>")


def _compose_hypertext(plan_dir: str, mode: str, show_title: bool = False):
    """mode: 'linked' (md with links) or 'html'."""
    ext     = ".html" if mode == "html" else ".md"
    out_dir = _os.path.join(plan_dir, "hypertext")
    _os.makedirs(out_dir, exist_ok=True)

    all_ids = _collect_node_ids(plan_dir)
    count   = 0

    # process index.md
    index_src = _os.path.join(plan_dir, "index.md")
    if _os.path.isfile(index_src):
        raw    = open(index_src, encoding="utf-8").read()
        linked = _inject_links(raw, "", all_ids, ext, plan_dir, show_title)
        title  = raw.splitlines()[0].lstrip("#").strip() if raw else "Index"
        out    = _os.path.join(out_dir, f"index{ext}")
        content = _md_to_html(linked, title) if mode == "html" else linked
        open(out, "w", encoding="utf-8").write(content)
        count += 1

    # process item files
    for fname in _os.listdir(plan_dir):
        m = _re.match(r'^item_([\d.]+)\.md$', fname)
        if not m:
            continue
        nid     = m.group(1)
        raw     = open(_os.path.join(plan_dir, fname), encoding="utf-8").read()
        linked  = _inject_links(raw, nid, all_ids, ext, plan_dir, show_title)
        title   = raw.splitlines()[0].lstrip("#").strip() if raw else nid
        outname = f"item_{nid}{ext}"
        out     = _os.path.join(out_dir, outname)
        content = _md_to_html(linked, title) if mode == "html" else linked
        open(out, "w", encoding="utf-8").write(content)
        count += 1

    print(f"[deepagent_tree] hypertext ({mode}): {count} files -> {out_dir}")


# ── main ──────────────────────────────────────────────────────────────────────

def run(chat, args: str):
    args = _ag.configure(args.strip(), chat)

    if args.startswith("compose"):
        rest  = args[7:].strip()
        mode  = "flat"
        for flag in ("--mode html_plain", "--mode linked", "--mode html"):
            if flag in rest:
                mode = flag.split()[1]
                rest = rest.replace(flag, "").strip()
                break

        # strip --ref before splitting to avoid it landing in plan_name
        ref_mode = ""
        if "--ref distinct" in rest:
            ref_mode = "distinct"
            rest = rest.replace("--ref distinct", "").strip()
        elif "--ref all" in rest:
            ref_mode = "all"
            rest = rest.replace("--ref all", "").strip()

        parts = rest.split()
        if not parts:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_tree compose <plan_dir> [output.md] [--mode flat|linked|html]")
            return
        show_plan  = "--plan" in rest
        rest_clean = rest.replace("--plan", "").strip()
        parts      = rest_clean.split()

        plan_name = parts[0] if parts else ""
        if not plan_name or plan_name.startswith("--"):
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_tree compose <plan_dir> [--mode flat|linked|html] [--plan] [--ref all|distinct]")
            return
        base = _os.path.join(_os.getcwd(), ".1bcoder", "planMD")
        plan_dir = plan_name if _os.path.isabs(plan_name) else _os.path.join(base, plan_name)
        if not _os.path.isdir(plan_dir):
            print(f"[deepagent_tree] not found: {plan_dir}")
            return

        all_ids = _collect_node_ids(plan_dir)

        if show_plan:
            plan_text = _extract_plan(plan_dir, all_ids)
            plan_file = _os.path.join(plan_dir, "PLAN.md")
            open(plan_file, "w", encoding="utf-8").write(plan_text)
            print(plan_text)
            print(f"\n[deepagent_tree] plan saved -> {plan_file}")

        if mode in ("linked", "html"):
            _compose_hypertext(plan_dir, mode, show_title=show_plan)
        elif mode == "html_plain":
            out = parts[1] if len(parts) > 1 else _os.path.join(plan_dir, "composed.html")
            _compose_html_plain(plan_dir, out, with_toc=show_plan)
        elif mode != "plan_only":
            out = parts[1] if len(parts) > 1 else _os.path.join(plan_dir, "composed.md")
            _compose(plan_dir, out, ref_mode=ref_mode)
        return

    if args.startswith("redo"):
        # /flow deepagent_tree redo <plan_dir> <node_id> [--review]
        #
        # Hand-edit the numbered `## N.` section in node_id's PARENT file
        # first (that section is what the child's own prompt is drawn from
        # via _extract_parent_section), then run this to wipe node_id's own
        # descendant subtree (backed up, not deleted -- see _superseded/)
        # and regenerate it + everything below it via the normal _expand
        # recursion, now reading the edited section.
        rest = args[4:].strip()
        review_flag = bool(_re.search(r'--review\b', rest))
        if review_flag:
            rest = _re.sub(r'--review\b', '', rest).strip()
        parts = rest.split()
        if len(parts) < 2:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_tree redo <plan_dir> <node_id> [--review]")
            return
        plan_name, node_id = parts[0], parts[1]

        base = _os.path.join(_os.getcwd(), ".1bcoder", "planMD")
        plan_dir = plan_name if _os.path.isabs(plan_name) else _os.path.join(base, plan_name)
        if not _os.path.isdir(plan_dir):
            print(f"[deepagent_tree] not found: {plan_dir}")
            return

        meta = _load_meta(plan_dir)
        if meta is None:
            print(f"[deepagent_tree] no {_META_FILENAME} in {plan_dir} — this plan predates "
                  f"`redo` support (or the file was moved/deleted). Cannot redo "
                  f"without the original task/plan_labels/maxdepth.")
            return
        task        = meta.get("task", "")
        plan_labels = list(meta.get("plan_labels", []))
        aspects     = list(meta.get("aspects", []))
        cfg         = meta.get("cfg", {}) or {}
        use_web     = meta.get("use_web", False)
        maxdepth    = meta.get("maxdepth", _DEFAULT_MAXDEPTH)
        if not task:
            print(f"[deepagent_tree] {_META_FILENAME} has no task recorded — cannot redo")
            return

        all_ids = _collect_node_ids(plan_dir)
        if node_id not in all_ids:
            print(f"[deepagent_tree] {node_id} not found in {plan_dir} — nothing to redo")
            return
        victims = _descendant_ids(node_id, all_ids)

        # re-derive node_id's title the same way the original _expand
        # recursion did: parse the (unedited-except-by-hand) parent file's
        # own numbered sections and pick the one node_id corresponds to.
        id_parts = node_id.split(".")
        if len(id_parts) < 2:
            parent_file = _os.path.join(plan_dir, "index.md")
            sec_num = int(id_parts[0])
        else:
            parent_id   = ".".join(id_parts[:-1])
            sec_num     = int(id_parts[-1])
            parent_file = _os.path.join(plan_dir, f"item_{parent_id}.md")
        if not _os.path.isfile(parent_file):
            print(f"[deepagent_tree] parent file missing for {node_id} ({parent_file}) — cannot redo")
            return
        parent_sections = _parse_sections(open(parent_file, encoding="utf-8").read())
        if sec_num < 1 or sec_num > len(parent_sections):
            print(f"[deepagent_tree] section {sec_num} not found in {parent_file} — cannot redo "
                  f"(has {len(parent_sections)} numbered section(s))")
            return
        title = parent_sections[sec_num - 1]

        use_review = review_flag or bool(cfg.get("review"))
        if use_review and not cfg.get("review"):
            cfg = dict(cfg, review=True)

        import time as _time
        import shutil as _shutil
        timestamp  = _time.strftime("%Y%m%dT%H%M%S")
        backup_dir = _os.path.join(plan_dir, "_superseded", f"{node_id}_{timestamp}")
        _os.makedirs(backup_dir, exist_ok=True)
        for vid in sorted(victims, key=lambda x: tuple(int(p) for p in x.split("."))):
            src = _item_path(plan_dir, vid)
            if _os.path.isfile(src):
                dst = _os.path.join(backup_dir, _os.path.basename(src))
                _shutil.move(src, dst)
                print(f"[deepagent_tree] backed up {vid} -> {dst}")

        chat_ctx       = _serialize_ctx(getattr(chat, "messages", []), 6)
        max_parent_ctx = 500
        stats          = {"files": 0}
        live_index     = _make_live_index(plan_dir, cfg, workers=None)
        review_state   = {"mode": "ask", "branch_depth": None} if use_review else None
        depth          = node_id.count(".") + 1

        print(f"[deepagent_tree] redo    : {node_id} in {plan_dir}")
        print(f"[deepagent_tree] subtree : {len(victims)} node(s) backed up and rebuilding")

        stopped_early = False
        try:
            _expand(chat, node_id, title, task, plan_dir,
                    depth=depth, max_depth=maxdepth, use_web=use_web,
                    plan_labels=plan_labels, aspects=aspects, stats=stats,
                    max_parent_ctx=max_parent_ctx, chat_ctx=chat_ctx, cfg=cfg,
                    live_index=live_index, review_state=review_state)
        except _StopGeneration:
            print("\n[deepagent_tree] stopped by user — partial output saved")
            stopped_early = True

        print(f"\n[deepagent_tree] redo done: {stats['files']} file(s) regenerated in {plan_dir}"
              + ("  (stopped early)" if stopped_early else ""))
        return

    if args.startswith("resume"):
        # /flow deepagent_tree resume <plan_dir>
        #
        # The plain (no-subcommand) path always calls _make_plan_dir(base),
        # which creates the first NON-existing planN directory -- meaning a
        # killed/interrupted run can never be resumed by just re-issuing the
        # same command, it always starts a brand new planN+1 from scratch.
        # `continue` doesn't cover this either -- it requires at least one
        # NEW plan: label and always targets a depth beyond the current
        # leaves, it can't just "finish this same maxdepth". `resume` is the
        # missing piece: reload the original task/labels/aspects/maxdepth
        # from _deepagent_meta.yaml (already saved on every run, even one
        # that gets killed seconds later -- see _save_meta call below) and
        # re-enter the exact same index-generate + expand loop the first run
        # used. _expand()'s own "if file already exists: skip" check (used
        # at every depth, not just top-level) does the rest: whatever was
        # already written stays untouched, only what's missing gets filled
        # in -- same principle deepagent_architect's --next/--loop resume
        # and deepagent_spec's own per-file skip already rely on.
        rest = args[6:].strip()
        review_flag = bool(_re.search(r'--review\b', rest))
        if review_flag:
            rest = _re.sub(r'--review\b', '', rest).strip()
        plan_name = rest
        if not plan_name:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_tree resume <plan_dir> [--review]")
            return
        base = _os.path.join(_os.getcwd(), ".1bcoder", "planMD")
        plan_dir = plan_name if _os.path.isabs(plan_name) else _os.path.join(base, plan_name)
        if not _os.path.isdir(plan_dir):
            print(f"[deepagent_tree] not found: {plan_dir}")
            return

        meta = _load_meta(plan_dir)
        if meta is None:
            print(f"[deepagent_tree] no {_META_FILENAME} in {plan_dir} — this plan predates "
                  f"`resume` support (or the file was moved/deleted). Cannot resume "
                  f"without the original task/plan_labels/maxdepth.")
            return
        task        = meta.get("task", "")
        plan_labels = list(meta.get("plan_labels", []))
        aspects     = list(meta.get("aspects", []))
        cfg         = meta.get("cfg", {}) or {}
        use_web     = meta.get("use_web", False)
        maxdepth    = meta.get("maxdepth", _DEFAULT_MAXDEPTH)
        if not task:
            print(f"[deepagent_tree] {_META_FILENAME} has no task recorded — cannot resume")
            return

        chat_ctx = _serialize_ctx(getattr(chat, "messages", []), 6)
        max_parent_ctx = 500
        stats = {"files": 0}
        use_review = review_flag or bool(cfg.get("review"))
        if use_review and not cfg.get("review"):
            cfg = dict(cfg, review=True)
        live_index = _make_live_index(plan_dir, cfg, workers=None)
        review_state = {"mode": "ask", "branch_depth": None} if use_review else None
        stopped_early = False

        print(f"[deepagent_tree] resume  : {plan_dir}")
        print(f"[deepagent_tree] maxdepth: {maxdepth}")

        try:
            index_path = _os.path.join(plan_dir, "index.md")
            if _os.path.isfile(index_path):
                print("[deepagent_tree] index.md already exists — skipping")
                index_content = open(index_path, encoding="utf-8").read()
            else:
                print(f"\n[gen] index: {task}")
                index_content = _generate(chat, task, task, "", focus=plan_labels[0] if plan_labels else "",
                                          aspects=aspects, chat_ctx=chat_ctx, label="index")
                if not index_content:
                    print("[deepagent_tree] failed to generate index — stopping")
                    return
                index_content = _ag.record(_ag.dir_for(_os.path.dirname(index_path)), "index", index_content)
                with open(index_path, "w", encoding="utf-8") as f:
                    f.write(f"# {task}\n\n{index_content}")
                stats["files"] += 1
                print(f"  -> index.md ({len(index_content)} chars)")
                # a person sees the root before anything grows from it (_agreement.check_index)
                checked = _ag.check_index(index_path, index_content, "deepagent_tree", plan_dir)
                if checked is None:
                    return
                index_content = checked

            top = _parse_sections(index_content)
            if not top:
                print("[deepagent_tree] no ## N. sections in index.md — check LLM output format")
                return

            print(f"\n[deepagent_tree] {len(top)} top-level sections, resuming to depth {maxdepth}...")
            for i, title in enumerate(top, 1):
                _expand(chat, str(i), title, task, plan_dir,
                        depth=1, max_depth=maxdepth, use_web=use_web,
                        plan_labels=plan_labels, aspects=aspects, stats=stats,
                        max_parent_ctx=max_parent_ctx, chat_ctx=chat_ctx, cfg=cfg,
                        live_index=live_index, review_state=review_state)
        except _StopGeneration:
            print("\n[deepagent_tree] stopped by user — partial output saved")
            stopped_early = True

        print(f"\n[deepagent_tree] resume done: {stats['files']} new file(s) generated in {plan_dir}"
              + ("  (stopped early)" if stopped_early else ""))
        print(f"[deepagent_tree] to join: /flow deepagent_tree compose {_os.path.basename(plan_dir)}")
        return

    if args.startswith("continue"):
        rest = args[8:].strip()
        review_flag = bool(_re.search(r'--review\b', rest))
        if review_flag:
            rest = _re.sub(r'--review\b', '', rest).strip()
        cm = _re.search(r'--ctx\s+(\d+)', rest)
        ctx_n_continue = int(cm.group(1)) if cm else 6
        if cm:
            rest = (rest[:cm.start()] + rest[cm.end():]).strip()
        plan_m = _re.search(r'\bplan:\s*(.+?)(?:\s+(?:list:|$))', rest + " ")
        list_m = _re.search(r'\blist:\s*(.+?)(?:\s*$)', rest)
        anchor = len(rest)
        if plan_m: anchor = min(anchor, plan_m.start())
        if list_m: anchor = min(anchor, list_m.start())
        new_labels  = [l.strip() for l in plan_m.group(1).split(',') if l.strip()] if plan_m else []
        new_aspects = [l.strip() for l in list_m.group(1).split(',') if l.strip()] if list_m else []
        plan_name = rest[:anchor].strip()
        if not plan_name or not new_labels:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_tree continue <plan_dir> plan: <new level label>[, ...] [list: a1,a2]")
            return

        base = _os.path.join(_os.getcwd(), ".1bcoder", "planMD")
        plan_dir = plan_name if _os.path.isabs(plan_name) else _os.path.join(base, plan_name)
        if not _os.path.isdir(plan_dir):
            print(f"[deepagent_tree] not found: {plan_dir}")
            return

        meta = _load_meta(plan_dir)
        if meta is None:
            print(f"[deepagent_tree] no {_META_FILENAME} in {plan_dir} — this plan predates "
                  f"`continue` support (or the file was moved/deleted). Cannot continue "
                  f"without the original task/plan_labels.")
            return

        task        = meta.get("task", "")
        plan_labels = list(meta.get("plan_labels", []))
        aspects     = list(meta.get("aspects", [])) + new_aspects
        cfg         = meta.get("cfg", {}) or {}
        use_web     = meta.get("use_web", False)
        if not task:
            print(f"[deepagent_tree] {_META_FILENAME} has no task recorded — cannot continue")
            return

        all_ids = _collect_node_ids(plan_dir)
        if not all_ids:
            print(f"[deepagent_tree] no nodes found in {plan_dir}")
            return
        leaves = sorted(
            [nid for nid in all_ids if not _child_ids(nid, all_ids)],
            key=lambda x: tuple(int(p) for p in x.split("."))
        )
        if not leaves:
            print(f"[deepagent_tree] every node in {plan_dir} already has children — nothing to continue")
            return

        chat_ctx = _serialize_ctx(getattr(chat, "messages", []), ctx_n_continue)
        saved = dict(chat.params)
        if "temperature" not in chat.params:
            chat.params["temperature"] = 0.8
        stats = {"files": 0}
        use_review = review_flag or bool(cfg.get("review"))
        if use_review and not cfg.get("review"):
            cfg = dict(cfg, review=True)
        live_index = _make_live_index(plan_dir, cfg, workers=None)
        review_state = {"mode": "ask", "branch_depth": None} if use_review else None
        max_parent_ctx = 500
        new_maxdepth = meta.get("maxdepth", 0)

        print(f"[deepagent_tree] continue : {plan_dir}")
        print(f"[deepagent_tree] leaves   : {len(leaves)}")
        print(f"[deepagent_tree] new level: {', '.join(new_labels)}")

        labels_out = plan_labels
        try:
            for leaf_id in leaves:
                leaf_depth = leaf_id.count(".") + 1
                title = _read_file_title(plan_dir, leaf_id)
                labels_for_leaf = _labels_with_new_at(plan_labels, leaf_depth, new_labels)
                labels_out = labels_for_leaf
                target_depth = leaf_depth + len(new_labels)
                new_maxdepth = max(new_maxdepth, target_depth)
                _expand(chat, leaf_id, title, task, plan_dir,
                        depth=leaf_depth, max_depth=target_depth, use_web=use_web,
                        plan_labels=labels_for_leaf, aspects=aspects, stats=stats,
                        max_parent_ctx=max_parent_ctx, chat_ctx=chat_ctx, cfg=cfg,
                        live_index=live_index, review_state=review_state)
        except _StopGeneration:
            print("\n[deepagent_tree] stopped by user — partial output saved")

        chat.params = saved
        _save_meta(plan_dir, task, labels_out, aspects, new_maxdepth, use_web, cfg)
        print(f"\n[deepagent_tree] continue done: {stats['files']} files generated in {plan_dir}")
        print(f"[deepagent_tree] to join: /flow deepagent_tree compose {_os.path.basename(plan_dir)}")
        return

    # ── preset (sets defaults, explicit flags override) ───────────────────────
    preset_web_n  = 3
    preset_fix    = None
    preset_scan   = None
    preset_prescan = False
    preset_ref    = False
    pm = _re.search(r'--preset\s+(\S+)', args)
    if pm:
        preset = pm.group(1).lower()
        args = (args[:pm.start()] + args[pm.end():]).strip()
        if preset == "quick":
            preset_web_n, preset_fix = 3, "top:2000"
        elif preset == "balanced":
            preset_web_n, preset_scan = 5, 200
        elif preset == "deep":
            preset_web_n, preset_scan, preset_prescan, preset_ref = 10, 200, True, True

    # ── web ──────────────────────────────────────────────────────────────────
    use_web = "--web" in args
    web_n = preset_web_n
    wm = _re.search(r'--web\s+(\d+)', args)
    if wm:
        web_n = int(wm.group(1))
        args = (args[:wm.start()] + args[wm.end():]).strip()
    elif use_web:
        args = args.replace("--web", "").strip()

    # ── fix ───────────────────────────────────────────────────────────────────
    fix_spec = preset_fix
    fm = _re.search(r'--fix\s+(\S+)', args)
    if fm:
        fix_spec = fm.group(1)
        args = (args[:fm.start()] + args[fm.end():]).strip()

    # ── scan ──────────────────────────────────────────────────────────────────
    scan_to = preset_scan
    sm = _re.search(r'--scan\s+(\d+)', args)
    if sm:
        scan_to = int(sm.group(1))
        args = (args[:sm.start()] + args[sm.end():]).strip()

    # ── prescan ───────────────────────────────────────────────────────────────
    use_prescan = preset_prescan or "--prescan" in args
    args = args.replace("--prescan", "").strip()

    # ── ref ───────────────────────────────────────────────────────────────────
    use_ref = preset_ref or "--ref" in args
    args = args.replace("--ref", "").strip()

    # ── rag ───────────────────────────────────────────────────────────────────
    # --rag           → project="default", store=cwd
    # --rag <name>    → project=name,      store=cwd
    # --rag <name> --rag-store <path>  → explicit store
    rag_project = None
    rag_path    = None
    ragm = _re.search(r'--rag(?!-)(?:\s+([^-\s]\S*))?', args)
    if ragm:
        rag_project = ragm.group(1) or "default"
        rag_path    = _os.getcwd()
        args = (args[:ragm.start()] + args[ragm.end():]).strip()
    # optional explicit store path (quoted or unquoted)
    rsm = _re.search(r'--rag-store\s+(?:"([^"]+)"|\'([^\']+)\'|(\S+))', args)
    if rsm:
        if rag_project:
            rag_path = rsm.group(1) or rsm.group(2) or rsm.group(3)
        args = (args[:rsm.start()] + args[rsm.end():]).strip()

    # ── rw (rag/web mix ratio) ────────────────────────────────────────────────
    # --rw N  → RAG gets N*10% of context budget, web gets (100-N*10)%
    # None    → current behavior: RAG wins if ≥300 chars (web skipped)
    rw_ratio = None
    rwm = _re.search(r'--rw\s+([\d.]+)', args)
    if rwm:
        rw_ratio = float(rwm.group(1))
        args = (args[:rwm.start()] + args[rwm.end():]).strip()

    # ── rule-6 backstop, position breadcrumb, final-level instruction ──────────
    # noblock/noposition are opt-OUT (checked/included by default); finalize is
    # opt-IN (off unless explicitly requested) -- see module docstring.
    noblock = bool(_re.search(r'--noblock\b', args))
    if noblock:
        args = _re.sub(r'--noblock\b', '', args).strip()

    noposition = bool(_re.search(r'--noposition\b', args))
    if noposition:
        args = _re.sub(r'--noposition\b', '', args).strip()

    finalize_text = None
    fzm = _re.search(r'--finalize(?:\s+"([^"]*)")?', args)
    if fzm:
        custom = fzm.group(1) or ""
        finalize_text = _DEFAULT_FINALIZE_TEXT + (f"\n\n{custom}" if custom else "")
        args = (args[:fzm.start()] + args[fzm.end():]).strip()

    # ── dedup (plan-wide near-duplicate detection via radogast, opt-in) ────────
    use_dedup = bool(_re.search(r'--dedup\b', args))
    if use_dedup:
        args = _re.sub(r'--dedup\b', '', args).strip()
    dedup_threshold = 0.85
    dtm = _re.search(r'--dedup-threshold\s+([\d.]+)', args)
    if dtm:
        dedup_threshold = float(dtm.group(1))
        args = (args[:dtm.start()] + args[dtm.end():]).strip()

    # ── review (interactive per-node gate, opt-in) ──────────────────────────
    use_review = bool(_re.search(r'--review\b', args))
    if use_review:
        args = _re.sub(r'--review\b', '', args).strip()

    maxdepth = _DEFAULT_MAXDEPTH
    m = _re.search(r'--maxdepth\s+(\d+)', args)
    if m:
        maxdepth = int(m.group(1))
        args = (args[:m.start()] + args[m.end():]).strip()

    ctx_worker_n = 0
    m = _re.search(r'--ctx-worker\s+(\d+)', args)
    if m:
        ctx_worker_n = int(m.group(1))
        args = (args[:m.start()] + args[m.end():]).strip()

    ctx_n = 6
    m = _re.search(r'--ctx\s+(\d+)', args)
    if m:
        ctx_n = int(m.group(1))
        args = (args[:m.start()] + args[m.end():]).strip()

    max_parent_ctx = 500
    m = _re.search(r'--max_parent_ctx\s+(\d+)', args)
    if m:
        max_parent_ctx = int(m.group(1))
        args = (args[:m.start()] + args[m.end():]).strip()

    task_file = None
    m = _re.search(r'--file\s+(?:"([^"]+)"|\'([^\']+)\'|(\S+))', args)
    if m:
        task_file = (m.group(1) or m.group(2) or m.group(3))
        args = (args[:m.start()] + args[m.end():]).strip()

    profile_name = None
    m = _re.search(r'--profile\s+(\S+)', args)
    if m:
        profile_name = m.group(1)
        args = (args[:m.start()] + args[m.end():]).strip()
    workers = None
    if profile_name:
        import sys as _sys
        import os as _os2
        # find _load_profile from the main chat module
        _chat_dir = _os2.path.dirname(_os2.path.abspath(__file__))
        _root = _os2.path.dirname(_os2.path.dirname(_chat_dir))
        if _root not in _sys.path:
            _sys.path.insert(0, _root)
        try:
            import importlib as _il
            _chat_mod = _il.import_module("chat")
            workers = _chat_mod._load_profile(profile_name)
        except Exception:
            pass
        if not workers:
            # try directly via chat object
            try:
                from chat import _load_profile as _lp
                workers = _lp(profile_name)
            except Exception:
                pass
        if workers:
            print(f"[deepagent_tree] profile  : {profile_name} ({len(workers)} workers)")
            for h, mdl, _ in workers:
                print(f"               {h}  {mdl}")
        else:
            print(f"[deepagent_tree] profile '{profile_name}' not found — running single")

    if workers and (use_dedup or use_review):
        print("error: --dedup/--review are incompatible with --profile "
              "(parallel mode has no per-node review point). "
              "Drop --profile for a supervised run, or drop --dedup/--review for an unattended one.")
        return

    plan_m = _re.search(r'\bplan:\s*(.+?)(?:\s+(?:list:|$))', args + " ")
    list_m = _re.search(r'\blist:\s*(.+?)(?:\s*$)', args)
    anchor = len(args)
    if plan_m: anchor = min(anchor, plan_m.start())
    if list_m: anchor = min(anchor, list_m.start())

    plan_labels = [l.strip() for l in plan_m.group(1).split(',') if l.strip()] if plan_m \
                  else ['overview', 'analysis', 'implementation']
    aspects     = [l.strip() for l in list_m.group(1).split(',') if l.strip()] if list_m else []
    task = args[:anchor].strip().strip("\"'")

    if task_file:
        if not _os.path.isabs(task_file):
            task_file = _os.path.join(_os.getcwd(), task_file)
        if _os.path.isfile(task_file):
            file_content = open(task_file, encoding="utf-8").read().strip()
            task = (task + "\n\n" + file_content).strip() if task else file_content
        else:
            print(f"[deepagent_tree] --file not found: {task_file}")
            return

    if not task:
        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_tree <task> [--web] [--maxdepth N] [--file task.txt]")
        print("       /flow deepagent_tree compose <plan_dir> [output.md]")
        print('  e.g. /flow deepagent_tree "heat equation as Cauchy problem in Java" --web --maxdepth 3')
        print('  e.g. /flow deepagent_tree --file task.txt --maxdepth 2')
        return

    base = _os.path.join(_os.getcwd(), ".1bcoder", "planMD")
    _os.makedirs(base, exist_ok=True)
    plan_dir = _make_plan_dir(base)

    chat_ctx        = _serialize_ctx(getattr(chat, "messages", []), ctx_n)
    chat_ctx_worker = _serialize_ctx(getattr(chat, "messages", []), ctx_worker_n)

    print(f"[deepagent_tree] task          : {task}")
    print(f"[deepagent_tree] maxdepth      : {maxdepth}")
    print(f"[deepagent_tree] chat ctx      : {ctx_n} msgs local / {ctx_worker_n} msgs workers ({len(chat_ctx)} chars)")
    print(f"[deepagent_tree] parent ctx    : {'unlimited' if max_parent_ctx == 0 else max_parent_ctx}")
    print(f"[deepagent_tree] plan          : {' -> '.join(plan_labels)}")
    if aspects:
        print(f"[deepagent_tree] aspects  : {', '.join(aspects)}")
    print(f"[deepagent_tree] web      : {use_web}" + (f" (n={web_n})" if use_web else ""))
    if fix_spec:
        print(f"[deepagent_tree] fix      : {fix_spec}")
    if scan_to:
        print(f"[deepagent_tree] scan     : compact to {scan_to} chars")
    if use_prescan:
        print(f"[deepagent_tree] prescan  : on")
    if use_ref:
        print(f"[deepagent_tree] ref      : tracking -> refs.json")
    print(f"[deepagent_tree] dir      : {plan_dir}")

    if rag_project:
        print(f"[deepagent_tree] rag       : project={rag_project} path={rag_path}")
    cfg = {
        "web_n":       web_n,
        "fix_spec":    fix_spec,
        "scan_to":     scan_to,
        "prescan":     use_prescan,
        "use_ref":     use_ref,
        "rag_project": rag_project,
        "rag_path":    rag_path,
        "rw_ratio":    rw_ratio,
        "noblock":     noblock,
        "noposition":  noposition,
        "finalize":    finalize_text,
        "dedup":            use_dedup,
        "dedup_threshold":  dedup_threshold,
        "review":           use_review,
    }
    if noblock:
        print("[deepagent_tree] noblock   : rule-6 bare-heading retry disabled")
    if noposition:
        print("[deepagent_tree] noposition: position breadcrumb disabled")
    if finalize_text:
        print(f"[deepagent_tree] finalize  : on ({len(finalize_text)} chars)")
    _save_meta(plan_dir, task, plan_labels, aspects, maxdepth, use_web, cfg)

    saved = dict(chat.params)
    if "temperature" not in chat.params:
        chat.params["temperature"] = 0.8

    stats = {"files": 0}
    live_index = _make_live_index(plan_dir, cfg, workers)
    review_state = {"mode": "ask", "branch_depth": None} if use_review else None

    # generate index
    stopped_early = False
    try:
        index_path = _os.path.join(plan_dir, "index.md")
        if _os.path.isfile(index_path):
            print("[deepagent_tree] resuming from existing index.md")
            index_content = open(index_path, encoding="utf-8").read()
        else:
            print(f"\n[gen] index: {task}")
            web_ctx = ""
            if use_web or cfg.get("rag_project"):
                print("  [web] searching root topic...")
                web_ctx = _web_research(
                    chat, task, task,
                    web_n=cfg["web_n"],
                    fix_spec=cfg["fix_spec"],
                    scan_to=cfg["scan_to"],
                    prescan=cfg["prescan"],
                    plan_dir=plan_dir if cfg["use_ref"] else "",
                    node_id="index" if cfg["use_ref"] else "",
                    use_ref=cfg["use_ref"],
                    rag_project=cfg.get("rag_project"),
                    rag_path=cfg.get("rag_path"),
                )
            index_content = _generate(chat, task, task, web_ctx,
                                      focus=plan_labels[0] if plan_labels else "",
                                      aspects=aspects, chat_ctx=chat_ctx, label="index",
                                      noblock=cfg.get("noblock", False))
            if not index_content:
                print("[deepagent_tree] failed to generate index — stopping")
                chat.params = saved
                return
            index_content = _ag.record(_ag.dir_for(_os.path.dirname(index_path)), "index", index_content)
            with open(index_path, "w", encoding="utf-8") as f:
                f.write(f"# {task}\n\n{index_content}")
            stats["files"] += 1
            print(f"  -> index.md ({len(index_content)} chars)")
            # a person sees the root before anything grows from it (_agreement.check_index)
            checked = _ag.check_index(index_path, index_content, "deepagent_tree", plan_dir)
            if checked is None:
                return
            index_content = checked

        top = _parse_sections(index_content)
        if not top:
            print("[deepagent_tree] no ## N. sections in index.md — check LLM output format")
            chat.params = saved
            return

        print(f"\n[deepagent_tree] {len(top)} top-level sections, expanding to depth {maxdepth}...")

        if workers:
            _expand_bfs(chat, top, task, plan_dir,
                        max_depth=maxdepth, use_web=use_web,
                        plan_labels=plan_labels, aspects=aspects,
                        max_parent_ctx=max_parent_ctx, workers=workers,
                        stats=stats, chat_ctx=chat_ctx_worker, cfg=cfg)
        else:
            for i, title in enumerate(top, 1):
                _expand(chat, str(i), title, task, plan_dir,
                        depth=1, max_depth=maxdepth, use_web=use_web,
                        plan_labels=plan_labels, aspects=aspects, stats=stats,
                        max_parent_ctx=max_parent_ctx, chat_ctx=chat_ctx, cfg=cfg,
                        live_index=live_index, review_state=review_state)
    except _StopGeneration:
        print("\n[deepagent_tree] stopped by user — partial output saved")
        stopped_early = True

    chat.params = saved
    total = stats["files"]
    print(f"\n[deepagent_tree] done: {total} files generated in {plan_dir}"
          + ("  (stopped early)" if stopped_early else ""))
    print(f"[deepagent_tree] to join: /flow deepagent_tree compose {_os.path.basename(plan_dir)}")
