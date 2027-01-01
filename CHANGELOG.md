# Changelog of pigit

## Unreleased

### Bug Fixes

- **`Ctrl+P` shows the diff preview on the workspace overview.** `toggle_side_preview()` already handled `WorkspacePanel`, the split pane already mounted the preview for that tab and the keyboard reference already listed the key there, but the panel had no binding, so the key fell through to nothing; it now toggles the same side preview the Status and Stash panels use.
- **The branch panel marks a tracked branch instead of repeating its name.** Every local row printed its upstream beside it, and the metadata block was as wide as the longest upstream name, so on a split screen the branch names were cut to `feature/zev/cu…` while the redundant `origin/…` had room. A branch tracking `<remote>/<same name>` now shows a `↗` mark; a differently named upstream still shows its name, capped at `BranchPanel.MAX_UPSTREAM_W` so it cannot squeeze the branch name. When a row still runs out of room the name is cut in the middle (`feature/zev…-level-sync`), not at the tail: `feature/zev/` is the part neighbouring rows share and the tail is what tells them apart.
- **The commit list no longer stops at 500 commits when a pinned ref is missing.** The stream that falls back from a dangling ref compared each batch against `_log_ref`, which the first batch had already moved to the resolved ref, so every batch after the first was dropped while the worker kept walking the rest of the history. The superseded check now compares against the ref the stream was started for.
- **Switching repositories clears the Commit tab.** `set_vm()` rebound the ViewModel and refreshed without dropping the previous repo's commits, so between the switch and the first batch `c` cherry-picked an old sha onto the new repo and Enter asked the new repo for an old row's diff. The list, the caches and the cursor are reset with the session.
- **A partial commit-body read no longer caches the missing commits as bodyless.** Only an entirely empty answer was retried; any sha git left out of a batch was stored as an empty body and never asked for again.
- **A body that arrives under the cursor keeps the cursor on its sub-row.** The top-up restored the commit index but not the sub-row, so the cursor snapped back to the COMMIT row while reading; it also scrolls the row back into view, since the rows above it just grew.
- **A streamed refresh keeps the cursor on its commit.** A refresh delivers the list in batches of 500 fresh rows, and `set_content` clamped a cursor sitting past the first batch's end; the cursor now follows its commit by sha (and its sub-row) once that commit lands, unless the reader has moved on in the meantime.
- **The Commit panel stops reserving meta width it could not align.** The padding was added to the front of an already right-aligned block, so it moved no pixel while shrinking the subject column on every row by the longest author name.

## 2.14.2 (2026-12-22)

### Features

- **`m` and `M` merge in either direction.** `m` used to be the only merge key, and it ran `git checkout` on the branch under the cursor, pulled it and merged the current branch into it -- a merge *out*, which then checked the old branch back out so the value of the key was easy to misread. It now takes the other direction as well: `m` merges the selected branch into the current one and stays there, `M` keeps the old behaviour, and both end on the branch the user was standing on. A remote ref is a legal source for `m` -- merging `origin/main` in is what the key is for -- but never a target. The command palette's `merge <branch>` follows the same rule instead of switching to the merged branch afterwards, and now runs the same guards as the key: a detached HEAD, the branch already checked out, or a dirty worktree each stop with a message instead of a failing checkout. The action id stays `branch.merge` (now on `M`) and the new direction is `branch.merge_from`, so a config that remapped `branch.merge` away from `m` and reused `m` for another action now has two actions on one key -- pigit reports that at startup rather than picking one. Both confirmations now say what they will do instead of asking a question that reads the same in either direction: the frame title names the direction (`⇄ Merge in` / `⇄ Merge out`, `↑ Push`), the body spells out `source → target`, the branch the sequence ends on, and what it runs, and the borders use the warning colour the sequencer confirms already had. The prompts say only what the sequence always does: the pull is skipped for a branch with no upstream.

### Improvements

- **A pull says whether the remote had anything for you.** `git pull` was run for its exit code: the app reported "Git pull completed" whatever happened, so `F` on an up-to-date branch looked exactly like `F` that brought twenty commits in, and the panels refreshed with no way to tell which. `GitApi.pull()` now returns git's own output, and the toast summarises it: `Already up to date` when there was nothing, the diffstat (`Pulled: 2 files changed, …`) when something came in. The two are coloured differently on purpose: a pull that found nothing changed nothing, so its toast carries no semantic colour at all. Push gets the same treatment, because it was opaque in the same way: `Push: nothing to push` or the ref update it sent.

### Bug Fixes

- **The overview lists every changed file instead of the first six.** A repository showed at most six file rows plus a `N more` line, and one past fifty changes started folded, so the files below that line existed nowhere in the list: the cursor could not land on them and `Ctrl+P` could not preview them. Every entry now gets a row and the list scrolls instead — `z` still folds a section by hand, which is now the only thing that hides a file. The parse-time cap of 200 paths per repository goes with it, since it was the second place the tail disappeared. Folding is now the only thing that hides a file, and it takes two keys: `z` folds the section under the cursor, the new `Z` folds or unfolds all of them, and a file row indents so its status letter starts in the repository's name column instead of under the fold arrow. `Y` copies the row's page: the repository path on a repo row, the file's absolute path on a file row -- absolute rather than the Status panel's relative path, because this page spans checkouts and a bare path would not say which one.

### Removed

- **`pigit -i` / `--information` and the `[info]` config section are gone.** The flag printed the repository's path, remote, branch and log head, which the TUI's header and Welcome sheet already show, and the command cost a `get_repo_desc` path in `GitApi` plus an `[info] repo_include` key that nothing else read. A config that still carries `[info]` now gets a warning naming the removed flag instead of being ignored in silence.

## 2.14.1 (2026-12-09)

### Improvements

- **An unconsumed bubbled event logs at DEBUG instead of warning.** `bubble_event` warned for every event that reached the top of the parent chain unconsumed, but most of them are broadcasts rather than commands: `selection_changed` is published so header, footer and preview subscribers can update their own state and return `None`, so "nobody consumed it" is the normal case. It was the dominant line in the runtime log and every record was written and flushed to the rotating file on each keystroke; it is diagnostic detail now, and the default INFO configuration never writes it.

### Performance

- **The 43.5KB gitignore template dict loads on first use.** `pigit/git/ignore/__init__.py` imported `IGNORE_TEMPLATE` — a 2811-line static dict — at module import time, so every `pigit` / `g` command that imports `pigit.git` paid for compiling it although only `--create-ignore` ever reads it. Wall time barely moves (the template is string literals); what changes is that the module and its dict are no longer loaded, allocated and resident in every other command.

### Bug Fixes

- **A member checkout opens as a repository, not as the workspace overview.** The config file was looked up from the starting directory upwards to the filesystem root, so starting pigit inside a member checkout showed the overview instead of that repository's own panels. Working in a repository is what a member checkout is for, and the overview is one `cd ..` away; only the starting directory is consulted now, which also removes the "is this directory inside a member repository" check — a member repository has no config of its own, so it simply opens as one. The config still wins over the `git rev-parse` probe, which is what keeps workspace mode reachable when the workspace root carries a `.git` of its own; `-w /path/to/workspace` still starts one from anywhere and `PIGIT_NO_WORKSPACE=1` still ignores the file.
- **Combined merge hunk headers are parsed rather than resetting the line numbers.** `@@@ -1,5 -1,5 +1,5 @@@` — one `-` range per parent plus one `+` range for the result — passed the `startswith("@@")` branch but not the unified-header regex, so both diff walks logged `Unexpected @@ line format` and reset the line-number counters to zero, on every refresh of a history with merges. The result-side `+` range now seeds the new-line counter and the leftmost parent range seeds the old one, since the single-number gutter cannot show every parent. Known limit, unchanged: the body-line classifier still reads combined lines with the unified heuristics, so a combined `- parent` line in a later column can shift a number by one.

### Removed

- **`repo mkbranch` and `repo switch` are gone.** They created or switched one branch across many managed repositories, with pre-flight checks, parallel execution and an auto-stash around uncommitted work — roughly 840 lines of handler, pre-flight and stash code for a batch workflow that turned out to have no callers and that the README never documented. This is a breaking change for anyone scripting them: the equivalent is now one `pigit cmd` run per repository, or plain `git` in a loop. `repo add`, `rm`, `update`, `ll`, `rename`, `cd`, `clear`, `report`, `fetch`, `pull` and `push` are unchanged.

## 2.14.0 (2026-12-08)

### Features

- **pigit starts in a directory that is not a repository.** A product checkout usually holds several repositories side by side, and running pigit in that parent directory failed with "not a git repository" even though every repository under it is one. A `.pigit-workspace.toml` in the parent names the members — declared, never discovered — and `-w/--workspace` points at one from anywhere. The config file wins over the `git rev-parse` probe rather than the other way round: that probe walks upwards, so a parent directory carrying a `.git` of its own (a monorepo root, a dotfiles home) would otherwise make workspace mode unreachable with no hint at all. A rejected config always says why and adds a line naming the fallback, because the next thing the user sees is "not a git repository" and the two have to be connected. `PIGIT_NO_WORKSPACE=1` ignores the file entirely, for a stray config above a repository that should keep starting in single-repo mode.
- **The overview page shows every member repository at once.** It is the sixth tab, so `1`-`5` keep the meaning they had; Tab totals come from the panel ring, so the header reads `Workspace [6/6]` without a second counter to keep in step. Rows come from one `git status --porcelain=v1 -z --branch -u` per member and no view model is involved, which is what lets the page list a repository the session has not opened. Clean repositories take one line, a repository with more than fifty changes starts folded, and the rest share whatever rows the terminal has left; the excess collapses into one summary line instead of pushing the next repository off screen. Paths are truncated from the left, because the framework cuts the tail and that is the one part of a path that identifies the file.
- **The side preview works on the overview page.** `Ctrl+P` on a wide terminal shows the diff of the row under the cursor, from that row's own checkout — the side is derived from the porcelain status the row already carries, the same rule Status applies, so a row previews exactly what opening it would show. It is a read, which is what makes it possible at all: no session, no working-tree gate, no view model. Staleness is keyed by repository, path and status, since two checkouts share file paths and a file that flips between staged and unstaged is a different diff.
- **`@` lists the workspace members instead of the global managed list.** The key cannot silently walk the user out of the workspace it was pressed in. Rows paint from config order immediately and gain branch, dirty markers and change counts once the background probe lands; the row formatter and the picker entries are the ones the managed-repo list already uses, so there is no second layout to keep in sync.
- **`6` explains itself outside a workspace.** The overview only exists in workspace mode, so the key is a no-op everywhere else — and now says which file would create one instead of doing nothing.

### Improvements

- **Repository-wide actions refuse on the overview page.** The page lists every repository while the session has one open, so `P`, `F`, `u`, `B` and the sequencer controls would land on that one while the cursor points at another; undo is the worst of them, since its confirmation names the action and not the repository. The refusal lives on the actions rather than on six keys bound to the page: Help sizes its key column from the widest row, so one six-key row pushed every description in the table a column left, and a keymap could not cover the actions that have no key at all (fetch, rebase abort, cherry-pick continue).
- **`Tab` / `Shift+Tab` descriptions no longer enumerate the page names.** They said "Status, Stash, Branch, Commit, Graph", which was wrong as soon as a sixth page existed and was copied verbatim into generated keybinding comments.
- **The Welcome sheet lists the overview page, and only when it exists.** The panel table is hardcoded, so a page missing from it was invisible to new users; a page listed where it cannot open is worse than none.

### Bug Fixes

- **A workspace config that names an unusable default still starts.** The default repository is now resolved by trying each member until one confirms, so a `default` pointing at a directory nobody cloned no longer refuses to open the ones that are there.
- **A workspace config that no member can satisfy says so, per member.** It used to fall through to "not a git repository (or any of the parent directories)", which is true and useless: the members are now listed with the reason git gave, so a typo in the config and a directory without `git init` are told apart.
- **A clean repository appears the moment it turns dirty.** Folding was decided once per repository and never revised, so a repository that started clean stayed folded after someone edited it and its file rows never appeared.

## 2.13.0 (2026-11-13)

### Features

- **The repo and worktree sheets move with Tab, and Enter confirms a filter.** Switching repos read `@ / p i Enter j Enter`: opening the sheet did not accept typing, and the Enter that left the filter box did nothing else, so a filtered selection needed two of them. `Tab` / `Shift+Tab` step forward and back — with the filter open, which is where `j` / `k` stopped working, since inside the box they are typing keys. The two sheets lose `j` / `k` rather than keep a shortcut that only works before you filter; the Welcome, Inspector and LogRef sheets keep them. Enter now activates the highlighted row while the filter is open, which is what `LogRefSheet` has always done, and a filter with no matches still lets Enter out. The sheet is keyboard-modal, so `Tab` means "next panel" again the moment it closes.
- **`Y` copies the branch name.** `Y` is the copy key on the other two list panels — the file path on Status, the SHA on Commit — and Branch had nothing on it. It copies the name of the row under the cursor. The clipboard write shells out, so it runs on a worker like the other two and reports through a toast: the name on success, a failure otherwise.

### Improvements

- **Visual mode follows the cursor, the way vim's does.** Entering it now selects the row under the cursor, moving extends or shrinks that run, and `Space` toggles a row the cursor never crossed. `v`, move, `a` — the obvious sequence — used to answer "No files selected", because the mode only selected on `Space`, and the key that did follow the cursor (`V`) then refused to act until you left it. The second mode and its guard are gone, and the header counts the selection (`3 selected`) instead of the cursor position.

### Bug Fixes

- **The full-screen diff re-reads itself when the content under it changes.** It was a snapshot taken when you pressed Enter: an edit in another terminal, a `git add` run elsewhere, or a hunk staged from the panel itself left it showing the state it was opened on — the hunk you had just staged stayed on screen as though it had not. The viewer now carries a way to re-run its own load, the observer re-reads whichever diff is presented once the Status rows land, and the side preview follows the same rows. Side and type are resolved together, so hunk commands address the side actually shown, `HEAD` moves are covered too, and a reload whose content is unchanged neither repaints nor moves the scroll position.
- **The preview stops repainting its highlighting after it appears.** The install painted with a mask guessed from the diff fragment alone, and the worker corrected it a frame later once it had read the whole file — so every diff whose hunk opened inside a docstring flickered, which was 5 of the last 12 commits. The sources now arrive with the diff and the mask is resolved before the install: one paint, nothing left to correct. A diff small enough to tokenize within a frame (400 lines) installs complete; a larger one still shows its text first, because waiting would leave the view empty.
- **The spinner waits for work that takes long enough to notice.** Staging one file runs `git add` for about 12 ms, and the spinner appeared the moment the key was handled and was gone before the next frame — a blink, not progress. It is armed 150 ms in now: work that finishes sooner never creates one and is reported by the badge the caller already shows, while slow work still gets it. A worker failure cancels the pending timer, so no spinner outlives its error toast.
- **`p` no longer opens a pull request.** On Branch, `p` opened the hosting provider's create-PR page while `P` — everywhere — pushes the branch: one Shift apart, one opens a web page and the other writes to the remote. Create-PR is `Shift+O`, which nothing else uses.

## 2.12.0 (2026-10-27)

### Features

- **A scrollbar rides the frame's right border.** A long diff, help page or preview said nothing about where you were: the only hint in the app was the diff's horizontal `← 42% →` on its bottom border, and vertical scrolling had none. `BoxFrame` owns the border cells every framed component draws, so the bar lives there — the thumb replaces `▐` cells on the right border column, the track is the border's own `│`, and nothing is added: no column, no background, no new widget. The thumb is proportional and the offset is clamped before the division, because a viewport that shrank after scrolling can leave the recorded offset past the end. It follows the frame's own foreground rather than a fixed tone — borders differ, accent on the active diff and dim on an inactive one and primary in Help, and one fixed colour sat darker than a primary border. Content that fits leaves the border untouched.
- **The confirmation dialog reports its position the same way.** It said `Confirm (3-7 of 12)` in the title — text, where every other framed view now has a bar. The title is `Confirm` again and the thumb on the right border carries the position.
- **Every page opens with a section rule, and the rule counts.** The rule is the only region separator this design has — no borders, no filled panel backgrounds — so a page without one started flush against the top edge and read as if it came from another app. Status, Stash and Branch wore it; Commit and Graph did not, and both do now. The label also moved to the left, where the content it names begins, and a muted counter follows it: `── Status · 2/24 ─────`. The denominator is the number of items, not rendered rows — an expanded commit puts several rows behind one item.
- **The header says which page of how many.** The tab slot read `Status [1]`, which named the key but not how many pages there were, so the number keys read as arbitrary digits. It reads `Status [1/5]` now, and the total comes from the panel ring rather than a literal, so adding a page cannot leave the counter behind. A view with no digit key, the diff detail, still renders just its name.

### Improvements

- **The side preview takes the width it can use.** The split gave the list a fixed share of the terminal — 35%, then 40% — so a wider terminal mostly widened the list, where past a point the extra columns are blank: a row is a path plus a status label, while the diff next to it can always use more. The preview starts at 130 columns now, a 60-column list plus a 70-column diff, the narrowest one still worth reading; the list holds 60 and gains one column for every five the terminal gains after 150, up to 120; everything else goes to the diff, which therefore ends up the wider pane. The width is a policy of columns rather than of share: a ratio that tapers as the terminal grows peaks around 275 columns and then falls, so widening the terminal would narrow the list.

### Bug Fixes

- **Column widths come from the interpreter's Unicode data.** The 38-range table was a frozen 2010 snapshot: 22,117 code points disagreed with the Unicode version Python ships, counting emoji as one column and most combining marks as one, so a row containing them shifted everything after it. Widths are asked of `unicodedata` now — nonspacing and enclosing marks zero, East Asian Wide/Fullwidth two, the rest one. The CJK unified block is unchanged; compatibility ideographs and the supplementary blocks move to two columns.
- **Emoji are measured as the glyph a terminal draws.** Composed sequences were measured as their parts: a woman technologist came out five columns, a family of three eight, a thumbs-up with a skin tone four, when each is a single two-column glyph. A U+FE0F selector widens the base UTS #51 lists, a two-column character after ZWJ joins the glyph before the joiner, and a skin-tone modifier folds into what it modifies. Invisible format characters — ZWSP, ZWNJ, ZWJ, BOM, the bidi controls — are zero-width, while the fourteen `Cf` characters that do draw stay one column. The alert dialog's wrapper compared one character at a time, where a selector can never be seen, and was the one place that could still paint over its own border.
- **The diff offset stays inside its content.** The setter clamped only the lower bound, and paint starts at the offset, so a value at or past the last line rendered an empty screen — reachable from the offset cache and the File History snapshot restore, not only from the public setter.
- **A framed browser is sized to the surface it paints.** `paint` recomputed the frame from the surface it was handed but left the inner browser at the size of its last `resize`, and the child draws from its own size: a narrower surface painted content over the right border, and a taller one drew only the old viewport rows while the surface had room.
- **A file header stays whole before the syntax tokens land.** The renderer's fallback strips a diff prefix from any line starting with `+`, `-` or a space, so a `---`/`+++` header was painted as `-- a/x` and `++ b/x` and corrected itself only once tokenization finished. On a large diff that is long enough to see.
- **The panel picker's key column lines up.** The key hint followed the name directly, so the bracket column followed the name's length: Stash and Graph, at five characters, sat one column left of Status, Branch and Commit at six.
- **The narrow-preview toast names the route that still works.** Below the preview threshold `Ctrl+P` said the preview needs more columns and nothing else — a dead end on the 80-column terminal where this most often happens, even though the content is one keypress away. It says Enter opens the full diff from Status and Stash, and that the Graph tab carries the log for Branch. Commit and Graph have no side preview at any size, so they no longer report a width problem for a key their panel does not bind.

## 2.11.0 (2026-10-13)

### Features

- **Run the commit editor's shortcuts by clicking them.** `Ctrl+Enter` only works where the terminal volunteers an extended keyboard sequence, and pigit parses those without ever asking for them: kitty and wezterm send one, herdr sends a bare `\r`, which is the byte a plain Enter sends. The status bar went on advertising a key that could not arrive. Its `Ctrl+Enter commit`, `Tab body` and `Esc cancel` are mouse targets now — the label already names the action, and a click needs no protocol. A press that moved is a drag, not a click, so sliding across the strip cannot commit on the way to cancel.
- **Check out a remote branch by creating the local one.** `c` refused a remote-tracking row outright. It now creates the branch the row implies, tracking it, and switches — the everyday `git checkout <name>` behaviour the CLI already had and the TUI did not. The remote ref goes in whole rather than as the name it shortens to, because two remotes can carry the same branch name. A local namesake is a warning rather than an error: there is nothing to create and nothing went wrong.
- **Every declared action is reachable from the command palette by name.** The palette was a hand-written list of 15 ids in a vocabulary of its own, so not one of the 152 declared actions could be found by typing its name. It is derived from the bindings now — the same rows the Help panel reads — and each row prints the description rather than the id. Fetch, continue-merge and the six sequencer controls existed only in the palette and are keyless bindings now, and each refuses when no such sequencer is running instead of running `git` and surfacing its error.
- **A panel whose load failed says so until it succeeds.** The failure reached only a three-second toast, so the panel went on claiming it was loading — on a first load, its skeleton was drawn for good — and with rows already loaded every key acted on a list that was quietly out of date. The header wears the error glyph now until a load succeeds, and a panel with nothing to show explains why in place of the skeleton. The toast stays: it says *this just happened*, where the mark says *this is still true* — and for a load nobody asked for, the toast is the only thing that reaches someone looking at another tab.

### Improvements

- **Stash is its own page.** It was a band pinned under Status, so the five panels the number keys and `Tab` cycled through were not the four pages that existed: pressing the Stash key moved the focus without ever changing the page. The five ring entries and the five pages are the same five things now, and Status gets back the rows the band held.
- **The cursor row is marked the same way on every list panel.** Commit banded its cursor row; Status, Stash and Branch marked theirs with an accent bar on the cursor column alone, which on a wide screen put the mark and the row it belonged to a hundred columns apart. All four wear the same band, which dims rather than disappears while a sheet is over the panel.
- **The darker surfaces are further apart.** The panel background, the hover row and the active row sat 6–12 values apart and read as a single tone; each rung is now about 10 from the next — the smallest step that still separates on a dark terminal without turning the surfaces grey.
- **The command palette no longer offers what would quietly do nothing.** Only the focus path is listed: leaving a tab cold-unmounts the panel you left, and nothing reloads it.

### Bug Fixes

- **pigit's status poll no longer takes the index lock.** `git status` is not read-only — it takes `.git/index.lock` to write back the stat cache it just refreshed — so a background poll landing on a checkout or a commit made that write fail with "Unable to create index.lock", which is how a merge flow ended in "Checkout back failed". Measured through pigit's own path, a poll against a checkout broke 231 of 240 checkouts; with `GIT_OPTIONAL_LOCKS=0`, none of 240. Nothing pigit does reads that cache back, and `setdefault` leaves a user who set the variable their own value.
- **A key pressed while a working-tree rewrite was running was reported as a failure.** A refusal is not an error: nothing was attempted. It goes to the header badge now, whose slot the spinner does not share — the old toast evicted the spinner, the one thing explaining why nothing had happened. Panel navigation is refused for the same reason: arriving at a panel mounts it, and Status reads the worktree the moment it appears.
- **The merge sequence stops hanging when the push never runs.** A busy network or an alert that never showed left it waiting on a callback that could not come, so it never checked out back and never cleared its state. It also leaves you on the page you were on instead of routing to Branch, and reloads the header as well as the panels — the push's own reload raced the checkout back.
- **The Branch page went blank when its scope matched nothing.** It set its message into the rows, but the row description returned no segments at all once the list was empty, so the page read as empty while quietly holding the text. Commit had a placeholder branch for exactly that case; every list page carries its message in the same place now.
- **A sheet stopped answering clicks after the terminal got shorter.** A sheet is anchored to the bottom edge and paints from the live surface height, but its click region was derived from the terminal height when it was last sized. Any height-only resize moved the sheet on screen and left the hit region behind, so a click was swallowed by whatever the stale region now covered. It reached every sheet, not only the commit editor.

## 2.10.0 (2026-10-08)

### Breaking Changes

- **The contribution graph left the Commit panel.** It was a strip under the commit list, toggled with `Ctrl+r`, and it only appeared on panels taller than 19 rows — so on a short terminal it did not exist at all. It is the **Graph** tab now (`5`), reachable at any height, and `Ctrl+r` went with the strip.
- **`app.commit_report_default` is retired.** The key turned that strip on and off; there is no strip. A config that still carries it now warns and is ignored rather than failing, the way `auto_refresh_interval` is, so nothing has to be edited by hand.

### Features

- **A Graph tab: the contribution heatmap, a per-author chart, and a punch card.** Commits by weekday and hour answer what the heatmap cannot — *what time of day* rather than *which day*. Each graph is a whole block now (its plot, its labels, its legend) reporting the size it needs, and the panel lays them out on a board that wraps them to the width it is given, so the arrangement follows the terminal instead of constants chosen for one size. A fixed wordmark takes the top rows: it does not wrap and does not pan with the graphs, and the panel's right edge clips whatever of it does not fit.
- **The graphs say what is off screen, and keep what you were reading in view.** A window onto a larger canvas looked like all there was, so each edge now carries a mark when the canvas continues that way. Narrowing the terminal re-flows the blocks — which wraps more, makes the canvas *smaller*, and used to drag the window back and lose the block you were on; the board now remembers the block the window was nearest to and scrolls it back into view.
- **The diff's file bar shows each file's `+N −M`.** It said which file of how many, not how big it was, so a commit touching twenty files opened onto a wall with no skeleton. The counts come from lines already in memory, so the bar costs no extra `git`.
- **An error toast is copied to the clipboard.** A toast lives three seconds and the clipboard does not — and a failure message is exactly what you would paste into an issue. Every toast is announced on a signal and the app copies the error ones; an empty message is skipped, because copying it would clear the clipboard.

### Improvements

- **The list panels share one row grammar.** Each had invented its own, so the column a row's identity started in depended on which panel you were looking at — and inside the Status panel, on which row: directory rows reserved one cell where file rows reserved four, putting their icons, and therefore their names, three columns apart. Prefixes are fixed-width lanes in a fixed order now, and an unused lane reserves its cells instead of collapsing. Two consequences are visible: the Commit panel's subject column no longer moves with the width of that row's refs — a commit carrying `(HEAD -> main, v0.4.0)` used to push its subject 24 columns right of the next row's — and the cursor is drawn with the same accent bar in every panel.
- **The Stash panel stops holding a quarter of the screen when it is empty.** Two lines of empty state under a header rule were being given a quarter of the screen, capped at ten rows, and every one of those rows came out of Status's own.
- **The diff gutter numbers only lines that are in a file.** It numbered whatever it could not classify, so a `git show` stream ran 0,1,2,… through the commit subject, then through `diff --git`, `index` and `new file mode`, and only then restarted at the hunk's own first line — three unrelated sequences sharing one column.

### Bug Fixes

- **An overlay drawn across wide characters threw its own row off by a column.** A wide glyph is stored as two cells, and every write replaced one half and left the other — which still renders a column, so the row came out one column wider or narrower than the terminal and everything after the split shifted with it. Opening Help over commit rows carrying CJK text put the popup's border a column off on each row it crossed, and whether it happened at all came down to the terminal width.
- **`exec` left its children an inherited stdin, and `git shortlog` reads the log from it.** A command that decides to read stdin waits for an EOF that never arrives while ours is an open pipe, and blocks its caller with nothing reported. `shortlog` with no revision is exactly such a command, which is how the test suite came to hang intermittently; it is now given `HEAD` explicitly, since feeding it an immediate EOF would trade a visible hang for a silently empty answer.
- **A merge commit's diff was read as a single file.** A combined diff opens each file with `diff --cc` and names one path, while every reader that decides where a file's block ends looked for `diff --git` — so the file bar listed no files at all, the second file's headers fell inside the first file's hunk, and not one content line of the merge was syntax-highlighted. The boundary is one predicate now, and it takes `diff --cc` and `diff --combined` the way it takes `diff --git`.

## 2.9.1 (2026-10-06)

### Breaking Changes

- **Skipping the danger confirmation is now something you ask for.** `pigit cmd` skipped it whenever the `CI` environment variable was set — a variable CI systems set by themselves — so a force push, a branch delete, a stash drop or a file restore ran unconfirmed there, including the double confirmation for destructive commands, with the user never choosing it. It now takes `--yes` (`-y`). Existing CI scripts that relied on the old behaviour need the flag; without it the command is refused rather than assumed, which is the safe direction.

### Improvements

- **commit and amend no longer block the UI**: they were the last two file actions still calling `git` on the UI thread, and `commit` is the one that runs a pre-commit hook — the case where the freeze is unbounded. Both now run on a worker behind a spinner. They also take the worktree gate, because they move HEAD and not just the index: a checkout running on a worker would otherwise move the tip the commit lands on. That gate incidentally closes a double-submit window the change opened — the editor sheet stays up while the worker runs, so a second `submit` is now refused with the busy message instead of racing the first.
- **Commit and Branch show a skeleton while loading**: only Status had one, so "empty" and "still loading" looked the same on the other two.
- **The footer shows `? Help`.** It listed only Inspect and Quit, so nothing pointed at `?` — the entry point to every binding that is not on screen.
- **The current branch is marked in text.** HEAD and an ordinary local branch rendered identical text, leaving colour as the only difference; the row now carries a `*`, the way `git branch` writes it.
- **Branch and Stash rows show their age.** Both lists were already sorted by date and neither displayed it — Branch asked git for `--sort=-committerdate` and then threw the date away. A missing date renders as nothing rather than a bogus age.

### Bug Fixes

- **The confirmation dialog could push its own buttons off screen.** `AlertDialog` took its height straight from the message, and a dialog taller than the terminal is drawn from row 0 and clipped at the bottom — taking the footer with it. A batch-undo confirm of a dozen records needed 31 rows on an 80x24 terminal, leaving neither OK nor Cancel visible and nothing to say Esc still worked. The body is now capped at what fits, the rest is reachable with the arrow and page keys, and the window position rides the frame title so the indicator costs no message rows.
- **Every user-facing string is English.** Seven were not: two identically worded toasts, two worktree guards, the reflog confirm, a fullwidth comma joining commands in the undo confirm, and one module header. The separator was the one that would have been missed — it is not a message but `describe_commands`'s join, which renders on the `Run:` line of every undo confirmation. A test now tokenizes every module and fails on a non-English string literal.
- **The repo registry is written atomically, and damage stays recoverable.** `dump_repos` truncated the destination and wrote in place, so a crash mid-write left a half-written file; `load_repos` folded "cannot parse" in with "not there" and returned empty for both. Together with `before_hook`, which rewrites the registry on every start, that turned damage into data loss: the next launch replaced the unreadable file with just the current repo. Writes now go beside the target and are moved into place, and a file that will not parse is set aside under a numbered `.corrupt` name first.
- **`repo clear` asks first.** It unlinked the registry with no prompt at all, which no other destructive path in the tool does.
- **A failed bulk run reaches the caller.** `repo fetch/pull/push` printed a summary and returned nothing, so the process exited 0 whether every repo succeeded or none did. A picker that could not run at all was worse: with no terminal and no explicit names it exited non-zero without a message, which was read as a cancellation — nothing printed, exit 0, in exactly the environment scripts run in.
- **An empty repository no longer reports a filter it never had.** The Commit panel printed "No matching commits." whenever the list was empty, including a fresh repository where no query had been typed.
- **Branch fields are split on NUL, not `|`.** A branch name may contain `|`, and such a name shifted every field after it — the name, the upstream and the ahead/behind counts all came out wrong, silently.

## 2.9.0 (2026-10-01)

### Features

- **Streaming commit history**: the list was capped at 300 commits and read in one shot, so every refresh materialised the whole log on a worker and then rebuilt every row on the UI thread — raising the cap alone could only jank. History now arrives in batches of 500 and is appended as it arrives, keeping the cursor, its sub-row and the scroll offset where they were; a cancelled read drops the generator and closes the `git` pipe. The cap becomes the `commit_log_limit` setting (20000, `0` for unlimited). Commit bodies are read for the rows around the cursor instead of prefetching 300 messages up front, cached per sha, so painting never runs `git`.

### Improvements

- **Working-tree operations no longer freeze the UI**: merge (`m`) and every Status panel file action — stage, stage all, discard, ignore, checkout ours/theirs — ran inline on the UI thread, costing one `git` subprocess per file. A stage-all after a large refactor froze the screen for the whole loop. They now run on a worker behind a spinner. The spinner had never painted in these paths either: `show_spinner` only sets the render flag, which the event loop services once the key callback returns — and it was the callback that was blocking.
- **Quitting no longer waits on background work**: the thread pool is not a daemon pool, so interpreter shutdown joined every worker. A `git pull` against an unreachable remote has no upper bound, which left the process alive after the terminal was restored, with nothing on screen saying why. Quitting with work in flight now asks first; answering yes drops the queued tasks and leaves without the join. An ordinary quit winds down exactly as before.

### Bug Fixes

- **Undo, failures and worktree rewrites**: `stash pop` recorded an empty undo payload, so `u` failed with `'stash_sha'` and silently consumed the record. Background worker failures were debug-logged and dropped, leaving a stale panel that read as "nothing more to show" — they now surface as a toast naming the action. A confirm-gated action whose dialog was refused (another modal open) did nothing at all, indistinguishable from a dead key. `can_merge`/`can_rebase` turned a failed probe into "go ahead" and would start a merge on a worktree they could not inspect. `create_branch` and `amend` were not reversible; both are now (amend reverses with a soft reset, so the pre-amend state comes back exactly).
- **Worktree gate coverage**: the single-flight gate only covered the panel view models. Merge, rebase, cherry-pick, the sequencer controls, undo, pull and `ignore` all rewrite the working tree too, so each now defers to it. Undo matters most: `rewind_head` guards on a clean worktree, and a half-written tree is exactly what makes that guard pass wrongly. Nine copies of the same refusal collapsed into one helper, and pull releases only a gate it actually took.
- **Wide characters**: horizontal scrolling clipped by character index while its offset was in columns, over-clipping any run starting with a wide glyph. A zero-width mark is now appended to the base cell the drawing loop is holding, never looked up in the row — reaching back risked editing a cell that is still the shared blank singleton, which would have drawn the mark on every blank cell for the life of the process. File-history subjects and the filter bar truncate by display width.
- **`NO_COLOR`**: honoured, after `PIGIT_COLOR_MODE` so an explicit request for colour still wins.
- **Diff viewer**: scrolling left hid the start of every line with nothing said about it, while the right edge has always drawn "…"; it now shows a matching marker. `slice_left_by_width` kept combining marks whose base it had just cut away, so a terminal drew the accent over the blank left by a half-cut wide glyph or over the previous word. The viewer also accepts arrow keys — it was the only list that did not — and global footer hints resolve from their bindings, so a remapped key shows up and `q` is no longer hidden.
- **Merge key help direction**: the binding merges the current branch into the selected one (the confirmation asks "Merge `<source>` into `<target>`?"), but the help text claimed the opposite. In-app description and both doc tables now match.

### Tests

- `TestRepo` built a fixed `tests/test_repo`, so two concurrent pytest runs re-initialised it under each other; it now uses `tmp_path_factory`. The commit panel gained the observe-driven-refresh regression test the other list panels already had.

## 2.8.0 (2026-09-17)

### Features

- **Commit author email**: the expanded (`z`) Author row and the Inspector commit snapshot now show the author's email beside the name (`Zev <zev@example.com>`). The email is carried through the commit log listing; authors without one still render name-only.

### Bug Fixes

- **Python multi-line strings**: an assigned or prefixed triple-quoted string (`ROW_SQL = """`, `f"""`, `r"""`) is recognised wherever it starts on the line, not only at the start of a line. Its body highlights as a string, and its own closing quotes no longer flip the rest of the file into docstring colour.
- **Word-level diff**: removals and additions are paired per change run instead of by index across the whole hunk (two runs in one hunk no longer compare across the context line between them), each run's two sides are diffed as one text stream so unequal counts still line words up with their counterparts, words are tokenised as whitespace-delimited runs like `git diff --word-diff` (a dotted name changes as a unit), and indentation is never marked.

## 2.7.0 (2026-09-09)

### Features

- **Sub-row navigation in expanded commit messages**: a `z`-expanded commit item that spans multiple rows now moves the cursor sub-row by sub-row, so long commit bodies can be read line by line instead of jumping straight to the next commit. Enter-actions still act on the commit under the cursor.

### Bug Fixes

- **Multi-line comment & conflict-marker highlighting in diffs**: the cross-line comment/docstring state is now resolved from the full old and new file content (git blob, or the worktree file for unstaged sides) instead of the truncated `-U3` fragment, so an edit in the middle of a block comment no longer gets colored as code, and real code after a `*/` that falls outside the hunk is no longer dimmed. The state scanner is also string-aware: a `/*` inside a string literal (e.g. a Go raw string) no longer dims the rest of a new file. Conflict markers (`<<<<<<<` / `=======` / `>>>>>>>`) render as markers in their own color instead of being tokenized as code, and no longer bleed comment state across sides.
- **Inspector and Welcome sheets scroll with the mouse wheel**.
- **Repo switcher shows live branch names**: the branch column reflects the repository's current branch and refreshes without blocking while the switcher is open.

### Performance

- **Render once per input batch**: the event loop redraws after a burst of queued input instead of once per event, removing ghost wheel scroll and redundant frame renders.

## 2.6.1 (2026-09-03)

### Features

- **Brand-accent diff border**: the full-screen diff viewer's border renders in the theme's brand accent while the diff is the active view, receding to the inactive tone when an overlay takes focus (fixes #81).
- **Onedir binary distribution**: a PyInstaller build (`pigit.spec` + `binary.yml`) ships macOS/Linux bundles attached to the GitHub Release on version tags. The bundle carries a single `pigit` executable; `g`/`r` become opt-in shell aliases (`alias g='pigit cmd'`, `alias r='pigit repo'`) instead of globally registered commands.

### Bug Fixes

- **Chinese filenames in tree mode**: git status now runs with `core.quotepath=false`, so non-ASCII paths arrive raw instead of octal-escaped strings that tree view then split into fake directories.

### Docs

- MkDocs site gains Archify runtime, sequencer, and palette diagrams.

### CI

- Docs deploy uses `actions/deploy-pages` v5, dropping the Node 20 deprecation warning.

## 2.6.0 (2026-08-31)

### Features

- **Reflog lightweight recovery**: `; reflog` in the command palette lists the last 50 HEAD reflog entries; picking one confirms then hard-resets to it (same dirty-worktree guard as undo), records a rewind point so the recovery itself is `u`-reversible, and the empty-undo toast now points at `; reflog`.

### Performance

- **Startup up to 54% faster**: `pigit -v` drops from ~210ms to ~97ms with zero git subprocesses spawned at import (termui modules loaded: 61 → 0). Repo bootstrap moves to the TUI/count/repo commands, `get_git_dir`/`get_git_common_dir` use git's absolute-path commands, observe initialization moves off the first frame (two-phase resolve/attach), and `asyncio` imports lazily in the async executor.

### Bug Fixes

- **AlertDialog wraps by display width**: full-width CJK characters no longer overflow the content box and paint over the dialog border (visible in the reflog confirm dialog).

### Refactors

- AlertDialog width is now terminal-derived (`max(40, term_cols*3//7)`) instead of scattered hardcoded 50/40 values.
- `add_repos(confirm=False)` skips re-confirming an already-validated path; `auto_append` now triggers only for TUI/count/repo commands.

### Docs

- New MkDocs user site with pigit-themed styling, published via GitHub Pages CI.

## 2.5.1 (2026-08-30)

### Features

- **Brand-color sheet edge rule**: every sheet (repo/worktree switcher, command palette, commit, rebase, log ref, bisect, recent, inspector, welcome) paints its facing-edge rule with the theme's brand accent, so pickers and drawers read as part of the product chrome. The ` · title · ` decoration is now a single app-side `sheet_core()` helper.

### Bug Fixes

- **Observe treats the Status tab as one unit**: the Status and Stash panels refresh together while the Status tab is active, so stash create/pop operations appear immediately instead of being ignored as a non-focused presentation leaf (fixes #79).

### Improvements

- **Word-diff highlights stand out**: intra-line additions/deletions render with italic plus a brighter background so they read at a glance against the base diff tint.
- README restyled with emoji section headers, hero badges, and freshly recorded interaction demos.

### Refactors

- **Sheet title becomes a verbatim slot**: the framework `Sheet` paints a caller-composed center slot (`title_core`) instead of wrapping ` · title · ` itself, keeping the format decision in the app layer.
- **ext/ slimming**: dropped the hand-rolled `Singleton` metaclass for a module-level `get_config()`, shrank `time_it` to a plain elapsed counter, deleted the dead `_do_*` delegates, and turned `ExecutorFactory` into module-level functions.
- Resolved pyright diagnostics across `PigitApplication` and the `Application` base (`min_terminal_size`, generic `_resolve_index`, `get_help_groups` typing).

## 2.5.0 (2026-08-29)

### Features

- **Command palette parameter completion**: `;` lists parameterized commands (checkout/merge/stage/gitignore) whose branch/file arguments complete from in-memory lists; typing a command + space switches the list to arg candidates, and Tab fills the selected candidate into the input.
- **Undo for merge/rebase/cherry-pick**: `u`/`U` now reverse a completed merge, rebase, or cherry-pick by resetting to the recorded pre-operation HEAD; every undo asks for confirmation showing what it reverses and the git command it runs, and refuses a hard reset while the worktree has uncommitted changes.
- **Nerd Font detection + fallback**: `icons: auto|on|off` replaces `file_icons`; `auto` enables glyphs on known Nerd Font terminals (kitty/WezTerm/Alacritty/Ghostty) and otherwise falls back to 1-cell plain symbols (also fixing the misalignment when icons were disabled). The generated config template emits the quoted `icons = "auto"` key with a regression test that parses the whole template.

### Improvements

- Command palette hint shows Tab completion; `u`/`U`/`@` help text reflects confirmation, undo scope, and in-place repo/worktree switching; `;` is no longer in the footer (still in Help and the Welcome sheet).

### Refactors

- Session history's reverse dispatchers become a single `_ReverseSpec(exec, describe)` registry; icon rendering converges on `resolve_icon` with the dir glyph moved into `ext.utils`.

## 2.4.0 (2026-08-29)

### Features

- **Multi-repo TUI**: clickable Header repo slot opens the switcher sheet; selecting a repo swaps the live session in place (RepoSession abstraction, token-guarded async, undo isolation per repo).
- **Worktree TUI**: `w` in the repo switcher lists `git worktree` trees and switches to one in place by reusing the repo-switch machinery; `+` adds a linked worktree (branch defaults to HEAD), `-` removes with a dirty `--force` confirm.
- **Bisect TUI**: `B` opens a status sheet showing the current commit, good/bad refs, and remaining steps; `s` starts (`good [bad]`, bad defaults to HEAD), `g`/`b` mark the current commit, `r` resets. Bisect and sequencers are mutually exclusive through a single gate (merge/rebase/cherry-pick/branch-checkout/repo-switch).
- **First-run Welcome sheet**: panel map + core keys, pointing at `?` for the full binding catalog.
- **Executable Help browser**: binding rows are runnable; click selects, double-click runs the bound action.
- **Anchored panel popup**: clicking a Header tab slot opens a picker anchored to the slot (dismiss on outside press or `esc`).
- **Push upstream confirm**: pushing a branch with no tracking ref asks before setting it as upstream.

### Bug Fixes

- Anchored picker no longer closes on the opening click's release — only an outside press dismisses it.
- Side preview stops reloading when the selection is unchanged.
- Sheets stay within the header/footer chrome: the footer now shows the open sheet's key hints instead of being covered, and the rebase sheet no longer duplicates them in its own footer.
- Welcome / Inspector top sheets no longer cover the header.

### Refactors

- Extract `RepoSession`; panel ViewModels become retargetable for in-place repo switches.
- Consolidate toast/sheet chrome reservation into `bottom_chrome_pad` / `top_chrome_pad`, sourced from the `HEADER_HEIGHT` / `FOOTER_HEIGHT` constants.

## 2.3.1 (2026-08-27)

### Features

- **List chrome**: OptionList owns the cursor column (`CURSOR` / `CURSOR_ACCENT`); Status / Branch / Stash use a `SectionRule` (accent when focused).
- **Header**: `*` current-branch marker (green clean / amber dirty) with live dirty updates from observe digests; compact upstream arrows.
- **Diff hunk headers**: accent-tinted row fill; adaptive line gutter (drops below narrow widths).
- **Toasts**: dock above the footer with stable card sizing; neutral toasts use the brand accent border.
- **Lazy panels**: skeleton loading bars; Status / Stash empty states with real next-step hints.
- **Status file icons**: Nerd Font prefixes beside names; opt out via config or `PIGIT_ICONS=0`.
- **Commit selection / contribution report**: full selected-row background; current-week heatmap tint; unpushed HEAD stays yellow; author line colors and legend aligned with heatmap Less.

### Bug Fixes

- Diff hunk headers keep horizontal scroll / truncation; line numbers clip to the gutter instead of overflowing into `+/-`.
- Loading / empty: force-notify when a refresh completes with an unchanged empty list so skeletons clear on clean trees.
- Header dirty dot stays fresh off the Status tab; pure worktree batches refresh dirty state without extra git subprocesses.
- Multi-line toasts keep trailing hint lines (truncate from the head).
- Diff horizontal scroll budget uses the adaptive gutter width.

### Improvements

- Named constants for hunk blend, skeleton widths, and footer height (toast pad tracks footer).
- Shared `GRAPH_PAD` keeps expanded commit rails aligned under the cursor mark.

## 2.3.0 (2026-08-26)

### Bug Fixes

- **Diff scroll / hunk jump**: DiffViewer owns `_lines` / `_line_i` instead of a nested TextBrowser scroll bag, so `]` / `[` near EOF still land on late hunks and path badge / file-history (`v`) resolve the correct file.

### Refactors

- **LineTextBrowser → TextBrowser**; **BorderedBrowser → BorderedTextBrowser** (widgets package + callers).
- TextBrowser exposes `lines` / clamped `scroll_i` / `replace_lines`; resize no longer permanently clamps deep scroll across viewport shrink/restore.
- Test layout: consolidate duplicated Column/Row and scattered cases; CI uploads coverage to Codecov.

## 2.2.0 (2026-08-26)

### Features

- **Diff as body detail**: DiffViewer sits in an exclusive body layer over Status / Branch / Commit (warm show/hide) instead of a fourth TabView page.
- **OptionList chrome bands**: optional header/footer slots with fitted band heights; Commit report migrates onto the list chrome.
- **CommitEditor widgets**: public `Label`, `StaticList`, and `ShortcutHints` replace private staged/hint helpers.
- **Panel fg hierarchy**: dim inactive presentation via `presentation_fg` on steal/focus without painting row backgrounds.
- **DiffContent**: parse/install path extracted from DiffViewer so content swaps stay atomic.

### Improvements

- **Mount vs visibility**: `ExclusiveView` (warm) / `TabView` (cold); `activate` → `mount`; paint gated by exclusive visible child; Diff pauses background work on hide.
- **Surface unify**: single drawing type (no separate subsurface type).
- **Component `paint`**: draw hook renamed from `draw` for consistency.
- **Theme**: contribution / graph colors route through `PigitTheme`.
- **App orchestration**: panel navigation and observe deps extracted from `PigitApplication`.

### Refactors

- **ItemList → OptionList** (module, widgets, panels, tests).
- Body tree typing: required attrs set in `build_root`; pyright-clean `pigit` package (`TAB_NAME` + `tab_name` property, typed browsers / ObserveDeps).

### Bug Fixes

- Product navigation tolerates an unbuilt body (tests / early paths) without crashing on missing `_body_view`.

## 2.1.1 (2026-08-22)

### Features

- **Command palette**: open-with catalog (`PaletteItem` id + description), context-aware sequencer actions, scroll cues, and sheet height from terminal budget.
- **Sheet height protocol**: children may implement `preferred_sheet_height`; `show_sheet` resolves and clamps (`max_fraction` when height is omitted).
- **Sheet edge chrome**: facing edge is a full-width `─` rule that can embed ` · title · ` (align left/center/right, default right).
- **Commit editor**: shortcut hint strip; staged list no longer paints a solid panel fill.
- Empty DiffViewer still draws box chrome.

### Bug Fixes

- Log-ref / palette tests stay aligned with height and title APIs (no stale `terminal_size` patches).
- Palette list slots use the same root height source as sheet resolution.

### Docs

- Refresh the architecture map in `CLAUDE.md`.

## 2.1.0 (2026-08-21)

### Features

- **Global Push / Pull (`P` / `F`)**: non-interactive `git push` / `git pull` on the current branch via `AsyncTask`, with a centered animated spinner (INFO chrome, min width), busy guard, and shared path with the command palette.
- **Alert dialogs by `FeedbackKind`**: replace `destructive=` with `kind=`; irreversible confirms use `ERROR`, caution confirms use `WARNING`, with theme chrome and Segment-styled OK/Cancel.
- **Help**: show bindings for the active panel, then Global only.

### Bug Fixes

- Header ahead/behind (`↑` / `↓`) sits next to the branch name instead of the centered Header slot.
- Merge-workflow push always settles checkout-back after the async push attempt (success or failure).
- Pull conflicts persist `mode=pull` merge state, surface git detail in the toast, and resume via `continue-merge` without branch checkout-back.
- Network sync `work()` never raises into `AsyncTask` (non-`GitError` becomes a failed outcome so busy/spinner clear).

### Improvements

- `GitApi.push()` with `GIT_TERMINAL_PROMPT=0` (same non-interactive env on `pull`).
- `ToastPosition.CENTER` and spinning `show_spinner(..., position=)`.

## 2.0.0 (2026-08-20)

### Breaking Changes

- **Python 3.11+ required** (dropped 3.10). Install with a 3.11+ interpreter (Ubuntu 22.04 system Python is 3.10).
- **`app.auto_refresh_interval` removed**: replaced by repo observation (`app.repo_observe`, `app.observe_worktree`). Legacy keys are ignored with a warning.
- **UI config under `[app]`**: nest former top-level TUI / keybinding tables under `[app]` (legacy sections warn and are ignored).

### Features

- **Repo observation**: StatMtime-based watch of `.git` metadata and (optionally) the worktree; panels refresh on real changes instead of a blind timer.
- **Inspector (`I`)**: frozen top-edge snapshot of the current selection (async load).
- **Cherry-pick (`c`)** from the Commit panel onto current HEAD.
- **Log another ref (`o`)** from Branch / Commit to browse that ref’s history.
- **Stash message prompt** on Status `s`; apply without dropping; confirm before drop.
- **Status `A` stages all**; amend moved to `m`.
- **Status tree toggle** with `Ctrl+t`.
- **Header** colors the repo name and current branch.
- **Commit contribution-graph** report strip.
- **termui Theme**: semantic color roles; widgets stop treating `palette.DEFAULT_*` as UI roles.
- **termui widgets**: Footer, CommandPalette, ItemList `/` search, SplitPane / BorderedBrowser, Sheet footer chrome, primitives (word-diff, gutter, calendar layout).
- **Grouped help** and tab metadata; `min_terminal_size` for Pigit.

### Bug Fixes

- Sheet open/dismiss syncs focus so the body dims on the first frame.
- Overlay `InputLine` releases focus grab on Enter submit (picker `/` filter).
- Observe: dir mtime discovers new refs/files; porcelain digest wakes Status on clean→Modified; metadata poll bounded.
- Status preview loads diffs by path (not stale `source_idx`).
- Commit panel clears refs cache before row rebuild; graph rows publish before items on load.
- Inspector snapshot build no longer blocks the UI thread.
- Cmd Tab completion no longer inherits branch completers incorrectly.

### Refactors / Tests

- Slimmer termui public façade and `primitives` package; app import ratchets.
- App-layer tests live under `tests/app/`.

## 1.11.2 (2026-08-18)

### Features

- **Panel cycling with Tab**: `Tab`/`Shift+Tab` cycles Status → Stash → Branch → Commit; number keys `1`–`4` jump straight to a panel. A focused inline input (e.g. an active search filter) keeps its keys ahead of these app-global shortcuts.
- **Branch log-graph preview**: on wide terminals the Branch tab shows a read-only native `git log --graph` preview with ANSI colors, `J`/`K` scrolling, and async loading so cursor moves never block the UI.
- **Toggle side previews with `Ctrl+p`**: Status/Stash toggle their diff preview, Branch toggles its log-graph preview, at runtime. `diff_preview_default` / `log_graph_default` config keys set the startup state.

### Bug Fixes

- **`p.u` upstream tracking**: the push/pull shortcut sets `origin/<branch>` tracking and the Branch panel shows the upstream.
- **Tree directory actions**: Status `a`/`d` on a directory row act on its whole file set.
- **ANSI-16 colors**: termui re-emits ANSI-16 palette slots as indexed SGR so 8/16-color terminals render graph and status colors correctly.
- **Picker selector header**: no longer has the dark background.

### Refactors

- **Preview chrome**: the side preview reuses the DiffViewer box instead of its own title chrome.

## 1.11.1 (2026-08-17)

### Features

- **Create pull request**: Branch panel `p` opens the host create-PR page in the browser (GitHub/GitLab/Bitbucket/Gitea/Codeberg) from the selected branch.
- **Amend from Status**: `A` amends HEAD with staged changes (`git commit --amend --no-edit`) after confirm.
- **Stash includes untracked**: Status stash runs `git stash push -u` so `??` files are included.
- **Help panel polish**: wider default width, right-aligned keys, `[Section]` headers, and mouse-wheel scrolling.

### Improvements

- **Keybinding tweaks**: Status `s` stashes / `V` visual-scroll; Branch `r` rebase / `R` rename / `ctrl f` scope.
- **Help and footer order**: panel `@bind_action` declaration order is navigate → open → primary → mode → rare.
- **Stash section chrome**: top rule `──── Stash ──` separates Status and Stash without panel backgrounds.
- **Mode context in help**: mode-gated actions spell the constraint in `desc` (help always lists them; `tip_when` only hides footer tips).
- **Search in help**: Status/Commit `/` search is a real `@bind_action` so it appears in Help.

### Bug Fixes

- **Empty Status Tab**: when the working tree is clean, `Tab` again moves focus to the Stash panel (was swallowed by `capture_key`).
- **External editor / Neovim**: stop the keyboard reader before `exec_external` so DSR/OSC replies are not stolen (fixes E1568-class failures when opening `$EDITOR` with `E`).

## 1.11.0 (2026-08-17)

### Features

- **Custom keybindings**: TUI actions are declared with `@bind_action` and can be remapped in config under `[keybindings]` (`namespace.action = "key"`). `pigit --create-config --with-keybindings` dumps commented defaults into the config file.

### Refactors

- **POSIX-only TUI**: the full-screen TUI no longer runs on Windows; `pigit` with no arguments exits with a platform message. CLI short-commands remain available.
- **AlertDialog `destructive`**: confirmation dialogs take `destructive=True` for irreversible actions (discard, delete branch, abort rebase, rewrite history) instead of `FeedbackKind.ERROR`. Toast and badge still use `FeedbackKind` for outcome.
- **Termui keyboard root**: `ComponentRoot` is the single key-dispatch entry (overlay → app bindings → focus leaf). Removed `_ApplicationEventLoop` and leftover compat aliases (`Cell`, `FlatCell(bold=True)`, ignored `reset_*` tokens). Focus and presentation walks are now two orthogonal hooks (`focus_child` / `presentation_child`).

### Bug Fixes

- **Paused rebase**: `rebase --continue` / `--skip` that land in another pause report as paused, not completed.
- **Untracked files**: merge and rebase are blocked when untracked files would be overwritten.

### Docs

- Overhaul the project README and complete the config documentation.

## 1.10.0 (2026-08-14)

### Features

- **Interactive rebase TUI**: a bottom-sheet panel edits the `git rebase -i` todo list visually — set pick/squash/fixup/drop/reword/edit per commit, reorder with `J`/`K`, then execute via the user's `$EDITOR`. Guards reject in-progress rebases/merges, merge commits, and dirty worktrees. Continue/abort/skip are reachable from the command palette.
- **Semantic feedback**: `show_toast` / `show_badge` / `AlertDialog.alert` accept a `FeedbackKind` (info/success/warning/error) that tints the toast border and prefix glyph (`i`/`✓`/`!`/`✗`), the header badge, and the dialog border. Destructive confirms (abort rebase, delete branch, rewrite history, discard hunk) render a danger-red border.

### Refactors

- **CLI command trimming**: removed duplicate and low-frequency short commands (`rb.i`, `c.o`, `t.p`, `w.stash`, `c.O`, `r.v`, `f.C`, `f.t`, `w.check`) and renamed `b.o` → `b.co`, keeping the `co` alias.

### Chores

- Update the bundled gitignore template.

## 1.9.0 (2026-08-13)

### Features

- **Mouse support**: the TUI is now mouse-operable — xterm SGR mouse parsing (`\x1b[<b;x;yM/m`), recursive hit-testing, click-to-focus panels, and wheel scrolling. `ItemList` rows are click-selectable, `DiffViewer` scrolls on wheel, and `AlertDialog` `[OK]`/`[Cancel]` are clickable.
- **File tree view**: the status panel renders changed files as a collapsible directory tree (config `tui.status_view`, default `tree`) with directory-level batch stage/discard.
- **Diff horizontal scrolling**: long diff lines scroll horizontally (`l`/`h`, `0`/`$`).
- **Auto-stash**: `repo mkbranch` and `repo switch` detect uncommitted changes, show details, and offer stash → execute → pop.

### Refactors

- **Git layer split**: `GitApi` is now a facade over domain submodules under `pigit/git/api/` (`_core`, `_branch`, `_commit`, `_status`, `_stash`, `_diff`, `_worktree`, `_merge`, `_fileio`, `_display`, `_errors`), removing duplicated logic.
- **cmdparse simplification**: dropped `from_dict`; `to_dict` no longer traverses argparse private internals.
- **Dead code removal**: removed unused helpers (e.g. `similar_command`).

### Bug Fixes

- **Shell injection in branch names**: branch names are passed through `shlex.quote()` when building shell commands.
- **Graceful exit outside a repo**: `pigit` exits with a styled message instead of an error when run outside a git repository.
- **Merge-state restore**: startup catches `GitError` when restoring a pending merge.
- **Inspector / commit cache fixes**: clear the renderer cache when toggling the inspector; remove explicit backgrounds from inspector border/separator; clear commit-bodies cache before rebuilding rows.
- **CLI styling**: ASCII art and the version number no longer use raw `@pink` markup.

### Tests

- **Adversarial GitApi tests**: edge-case coverage for the `GitApi` facade and `api/` submodules (path binding, error paths, sentinels).
- **Mouse tests**: SGR parsing, hit-testing, session escape output, and routing.
- **Test suite cleanup**: removed no-assertion tests and merged duplicate invalid-index cases.

### Chores

- Format the codebase with `black`.
- Ignore lore knowledge-base directories (`.pi/`, `.pikb/`).
- Add project guidance (`CLAUDE.md`).

## 1.8.16 (2026-07-01)

### Diff — Word Diff

- **GitHub-style local word diff**: paired `-`/`+` lines within hunks are compared at the word level using `difflib.SequenceMatcher`; changed words get green/red background highlights via `bg_word_diff_add` / `bg_word_diff_del` theme tokens.
- **GitHub-aligned tokenization**: text is split at word-boundary transitions (`isalnum() or '_'` vs non-word chars) so that punctuation changes (`foo.bar()` → `fooBar()`) highlight only the affected sub-range.
- **Config-driven**: `tui.word_diff` in config, default `True`. No runtime toggle key — word diff is a visual enhancement on top of normal unified diff.
- **Per-token background override**: `_draw_tokens` now accepts 4-tuple render tokens `(text, fg, width, word_diff_bg_or_None)`, allowing individual tokens to carry a background color different from the line background.

### Bug Fixes

- **OSC/DCS/APC/PM escape sequences dropped**: `match_esc_sequence` now recognizes and discards ST-terminated sequences (`\x1b]`, `\x1bP`, `\x1b_`, `\x1b^`) as whole units. Previously, an OSC 11 color report from the terminal (e.g. `\x1b]11;rgb:...\x07`) was split into `esc` + plain characters, causing the embedded `;` to toggle the command palette and `rgb:` text to leak into the input field when returning from an external editor.
- **stdin flushed on resume**: `Session.resume()` now calls `termios.tcflush(TCIFLUSH)` after restoring cbreak mode, discarding any stray bytes left in the terminal input buffer by external full-screen programs.

### Refactors

- **TabPanel**: introduces `TabPanel(Column)` with declarative `tab_name` / `tab_key` metadata so `TabView` no longer needs an external tab config lookup.
- **Typed accessors**: `PigitApplication` uses explicit typed attributes (`_tab_view: TabView`, `_body_row: Row`, etc.) instead of `by_id()` lookups for key body components.
- **EventDispatcher extraction**: component event dispatching (bus integration, bubble, overlay routing) moved to `_component_event.py`.
- **EventBus subscriber alignment**: header and preview panel updates moved from the monolithic `on_event()` to individual `EventBus` subscribers.

## 1.8.15 (2026-06-11)

### Performance

- **Non-blocking keyboard input**: `KeyboardInput` now runs in a background daemon thread that feeds semantic keys into an internal queue. The event loop polls keys, `AsyncTask` results, and timers without blocking on `select()`. This eliminates the multi-second delay that could occur on status-panel `a`/`d` operations when the auto-refresh timer was active.
- **Diff hunk scan cache**: the current file path is cached while navigating hunks, avoiding a per-frame re-scan of the diff structure.
- **Commit Segment cache**: `Segment` objects are pre-built once and reused, reducing per-frame allocations in the commit renderer.

### TUI — EventBus

- **Framework-level EventBus**: `Application` now owns an `EventBus`; chrome panels (Footer, Inspector) subscribe to `selection_changed` / `mode_changed` themselves instead of relying on a monolithic `on_event()` god object.
- **Weakref-based Signal subscriptions**: `Signal.subscribe()` stores `WeakMethod` references, preventing leaked bound-method references when components are destroyed.

### Async

- **Non-blocking patch apply**: `git apply` now runs via `AsyncTask` so the TUI remains responsive during large patches.
- **Clipboard integration**: `AsyncTask`-backed clipboard read/write (`p` / `P` in diff view) with `xclip` / `xsel` / `pbcopy` / `wl-copy` auto-detection.
- **Syntax-highlighted diff rendering**: diff content is tokenized on demand in a background thread; languages are detected from the file path.

### Refactors

- **Overlay API extraction**: `LayerStack` overlay APIs (`show_toast`, `show_sheet`, `show_modal`) moved to standalone module; `Toast` manages its own timer lifecycle.
- **BoxFrame border-only API**: `Border` class removed; `BoxFrame` now supports border-only rendering with simplified API.

## 1.8.14 (2026-06-03)

### Diff — Time-travel File History

- **`v` in commit diff view**: opens a file-history browser showing the file content at the selected commit. Only available when the cursor is inside a hunk (file path shown in the bottom bar as a visual cue).
- **`p` / `n`**: navigate to older / newer commits that touched the same file.
- **`d` / `Esc`**: return to the diff view; previous scroll position is restored.
- **Syntax-highlighted rendering**: file content is tokenized with language detection from the file path.

### TUI — Auto Refresh

- **Generic timer mechanism**: `AppEventLoop.add_interval()` / `remove_interval()` for periodic callbacks without threading.
- **`tui.auto_refresh_interval` config**: default `10.0` seconds; set to `0` to disable. Auto-refreshes the active panel while the TUI is idle.
- **Overlay-aware**: refresh is skipped when a modal, sheet, or popup is open to avoid disrupting user input.
- **Panel-level refresh priority**: panels with their own `refresh()` method (e.g., `StashPanel`) are refreshed directly; otherwise the underlying ViewModel is refreshed.

### Theme & Rendering

- **`FlatCell` transparent defaults**: `fg` and `bg` now default to `None` (terminal default) instead of `palette.DEFAULT_FG` / `palette.DEFAULT_BG`. Renderer emits `\033[49m` / `\033[39m` for transparent cells.
- **Theme normalization**: app layer uses semantic `THEME.*` colors exclusively; direct `palette` references removed from diff rendering.
- **Fixed black blocks in diff viewer**: unfilled interior cells no longer render as black; context lines use terminal default background.
- **`AppFooter` simplified**: removed explicit `bg` settings, relying on terminal default.

### Status Panel

- **`Y` copies file path**: selected file path is copied to the system clipboard.

### Input

- **xterm `modifyOtherKeys` support**: parses CSI 27 sequences (e.g., iTerm2 `Ctrl+Enter`) so key bindings work reliably across terminal emulators.

### Refactors

- **`arg_completion` unified**: all `@command` decorators now use `list[CompletionType]` with an empty-list default, eliminating `None` / single-value inconsistencies.
- **`TuiConfig` dependency injection**: `PigitApplication` receives `TuiConfig` via `__init__` instead of constructing `Config()` internally.

## 1.8.13 (2026-06-01)

### Session History

- **Undo stack**: one-key reversal with `u`; `U` opens a sheet overlay to browse and reverse past actions.
- **RecentActionsPanel**: sheet overlay showing history records with relative timestamps and panel hints; `Enter` reverses to selected action, `Esc` closes.
- **ReverseCommand**: serializable command-pattern objects for every reversible action (stage, discard, ignore, commit, stash, checkout, rename, delete branch).
- **VM integration**: `StatusViewModel` and `BranchViewModel` push reverse commands to `SessionHistory` after successful operations.
- **Blob capture for discard undo**: untracked files are base64-encoded; tracked files store `blob_sha` via `git hash-object -w` for byte-for-byte restoration.

### Commit Editor

- **Inline commit editor**: subject/body fields with real-time lint bar inside a sheet overlay; `Tab`/`Shift+Tab` cycles focus, `Ctrl+Enter` submits, `Esc` cancels.

### Stash

- **StashPanel in Status tab**: stash list rendered at the bottom of the Status panel with column focus cycling; `z` to push, `Z` to pop latest.

### Diff

- **Hunk Mode**: press `H` in diff view to toggle inline hunk staging/unstaging.

### UI / Layout

- **Adaptive split layout**: on large terminals (≥120 cols), Status/Branch panels show a `PreviewPanel` side-by-side with the file/branch list.
- **Theme refresh**: cyan replaced with pearl/sky-blue/purple palette; consolidated into a single `THEME` object.

### Help

- **Dynamic panel width**: `HelpPanel` now uses content-adaptive width based on key-column width and average description length, clamped between min/max caps.
- **Auto-wrap long descriptions**: descriptions are wrapped at word boundaries with aligned continuation lines.
- **Global help group**: app-level bindings (`Q`, `?`, `;`, `I`, `1/2/3`, `u`, `U`) are now documented in the help panel.
- **Static HelpPanel**: footer hints renamed to `footer_hints` and trimmed to top-4 entries.

### TermUI

- **Event bubbling**: `presented_child` and `handle_key` delegation for component-tree event routing.
- **Overlay dispatch priority**: overlays now receive keys before app-level bindings, preventing global shortcuts from hijacking modal/sheet input.
- **Sheet focus sync**: fixed focus restoration when closing sheet overlays via `Esc`.

### Inspector

- **Toggle layout fix**: inspector layout and empty-content handling on first show fixed.

### Repo

- **Branch switch hint**: suggests `-c/--create` when the target branch does not exist in `repo switch`.

## 1.8.12 (2026-05-26)

### Diff

- **Per-file language detection**: `DiffViewer` now scans `diff --git` and `+++ b/...` headers to determine the language of each file segment in a commit diff, instead of using a single language for the entire diff.
- **Plain meta-info rendering**: commit hash, Author, Date, and commit message lines (before the first `diff --git`) are rendered as plain text without syntax tokenization. Diff file headers (`---` / `+++`) are also plain.
- **`compute_multiline_mask` per-line languages**: signature changed from `(lines, lang: str)` to `(lines, line_langs: list[str])`; docstring and block-comment state resets at file boundaries.

### TUI — ViewModel Layer

- **Introduced ViewModel layer**: `StatusViewModel`, `BranchViewModel`, and `CommitViewModel` decouple data loading from UI panels via Protocol interfaces and reactive `Signal` objects.
- **SearchFilter composition**: replaced `SearchMixin` with a standalone `SearchFilter` class used by `StatusPanel` and `CommitPanel`; eliminates multiple-inheritance complexity.
- **Signal binding lifecycle fix**: bindings are now established in `activate()` and torn down in `deactivate()`, fixing stale subscriptions when returning from diff view to status/commit panel.

### Branch

- **Delete branch with `d`**: `BranchPanel` supports deleting the selected branch with confirmation.

### Repo

- **`repo ll` author email**: author column now shows name + email; email `@` symbols no longer break markup parsing.
- **`repo ll` branch status colorization**: branch status symbols are color-coded.
- **`repo ll` pager output**: streams through `page_output` / `less -FRX` on TTY.
- **Batch branch switch**: `repo switch` supports switching branch across multiple managed repos with picker selection and summary output. `fetch`, `pull`, and `push` aligned with the same picker + summary pattern.

### Command

- **Colorized command list**: `pigit cmd -l` output groups commands by category with color-coded headers and a unified danger marker (`*`).
- **Pager for command list**: `pigit cmd -l` pipes through pager when stdout is a TTY.
- **Repo subcommand help**: missing repo subcommand now shows full help instead of an error.

### Picker

- **Help entries for all picker types**: all built-in pickers expose `get_help_entries()` for the `?` overlay.
- **Cursor-only bold**: removed MRU-item bolding; bold is applied only to the cursor row.

### Refactor

- **Handler extraction**: `OpenHandler` extracted from `RepoCommandHandler`; repo pickers and cmd picker moved from `git/` module to `handlers/`.

## 1.8.11 (2026-05-21)

### Repo

- **Metadata caching**: `repo ll` caches branch, status, commit hash, message, author, and timestamps per repo in `repos.json`, keyed by `.git/index` mtime for freshness.
- **`repo update`**: refresh cached metadata for all or selected managed repos; runs in parallel via `ThreadPoolExecutor` with real-time progress output.
- **Extended meta fields**: `_fetch_repo_meta` now captures `commit_time` (Unix timestamp), `ahead`, and `behind` counts for each repo.
- **Parallel `refresh_meta` refactor**: switched from serial loop to concurrent worker pool; method now yields results as a generator so callers receive progress incrementally.

### Shell Completion

- **Repo name completion**: bash and zsh completion scripts read managed repo names from `repos.json` and offer them as candidates for `repo rm`, `repo update`, `repo rename`, `repo cd`, `repo mkbranch`, and `repo fetch|pull|push`.
- **Zsh case-statement fix**: added missing `;;` to close the `args)` branch in the generated `case $state` block, resolving the zsh parse error on script load.

### Parser

- **Decorator-level argument groups**: `@argument(..., group="name")` groups arguments under named sections in help output; `group_configs` on `@command` controls group titles and descriptions.

### Config

- **Styled warning output**: `output_warnings()` now prints a bold red header bar with `@bold(@red())` markup, and auto-wraps long messages to terminal width (max 72 chars) with indent-aligned continuation lines.
- **Version-mismatch message fix**: added missing spaces between sentences in the outdated-config warning.
- **Warnings go to stderr**: `output_warnings()` now prints to `sys.stderr` so warning text no longer contaminates stdout-oriented output such as shell completion scripts.

### Info

- **`pigit -f` rewrite**: git config display now shows section headers in `@bold(@red())`, keys aligned and colored `@green()`, and values with `@@` escaping to prevent markup mis-parsing (e.g. email addresses).
- **Pager support**: `pigit -f` automatically pipes output through `less -FRX` when stdout is a TTY, matching `git log` behavior; non-TTY output remains direct print.

### Tests

- **Coverage expansion**: new tests for termui components, CLI parsing, and core modules.
- **Flaky test fix**: `test_async_task_race` stabilized with deterministic `threading.Event` synchronization.

## 1.8.10 (2026-05-20)

### Shell Integration

- **`pigit --init` replaces `--complete`**: `run_shell_init()` in the new `pigit/init.py` generates both shell completion scripts and a `pigit` wrapper function. The wrapper enables automatic `cd` after `pigit repo cd -p` by intercepting the sub-command, writing the selected path to a temp file, and changing directory in the parent shell.
- **Supported shells**: bash, zsh, and fish. Auto-detects from `$SHELL` when no shell is specified.
- **`shell_complete()` is now pure**: returns the completion script as a string instead of printing to stdout. Callers control output.

### Repo

- **`repo cd` no longer spawns a shell**: resolves the target repo path and returns it (or writes to `--output-file` for shell IPC). This enables the new `pigit --init` wrapper to perform the actual `cd` in the parent shell.
- **`repo cd --pick`**: the interactive picker returns the selected path directly; the executor-based shell-spawn path has been removed.

### Documentation

- **README restructured**: TUI Mode promoted to the primary section; Quick Start and Installation moved earlier; added `pigit open` documentation; reorganized Feature list.

## 1.8.9 (2026-05-18)

### Repo

- **`repo ll` author column**: commit author (name + email) added to `repo ll` full output; format string extended to `%s (%cd)||%C(auto)%d||%an <%ae>`.
- **`repo ll` empty-commit crash fix**: repos with no commits no longer crash on `||` split failure; guard checks for separator presence before parsing.
- **`repo ll --filter` fuzzy name search**: `--filter <query>` performs case-insensitive fuzzy match on managed repo names.
- **`repo mkbranch` batch branch creation**: create a new branch across multiple managed repos in parallel; supports `--checkout`, `--base`, `--force`, and `--dry-run`; pre-flight checks validate repo validity, branch existence, and workspace cleanliness.

### Picker

- **Git status in cmd picker**: picker rows show repo status symbols (unstaged `*`, staged `+`, untracked `?`) and category grouping with collapsible headers.
- **Background hover highlight**: cursor row uses `BG_HOVER` for clearer visual focus.
- **Filter key routing fix**: when filter input (`/`) is active, all keys route to `InputLine` instead of being intercepted by app-level bindings; Enter correctly confirms and hides the filter.
- **Repo picker default filter state**: picker no longer starts with filter input visible; `j`/`k` navigation works on first launch.

### TermUI

- **Reactive module public**: `pigit.termui.reactive` (`Signal`, `Computed`, `ValueRef`, `bind_signals`) is now a public subpackage; removed from `__init__.__all__` to avoid import-time side effects.
- **Widgets/layouts subpackages**: `pigit.termui.widgets` and `pigit.termui.containers` are now proper subpackages; imports reorganized.
- **Pylance type errors resolved**: tightened return types, fixed self-reference annotations, and resolved pyright diagnostics across `termui/`, `cmdparse/`, and `ext/`.
- **`exec_external` renderer cache fix**: renderer cache is cleared after resuming from an external process (e.g. `$EDITOR`) to prevent stale frame content.

### Git

- **`stash` includes untracked by default**: `git stash` now passes `--include-untracked` so new files are preserved.
- **A/AM status treated as tracked**: files added to the index (`A`, `AM`) are correctly shown in diff view instead of being skipped.

### App

- **Terminal too small friendly message**: when the terminal has fewer than 5 rows, a descriptive error message is shown instead of a generic crash; runtime output is dimmed for less visual noise.
- **Merge `emit()` parameter collision fix**: resolved keyword argument shadowing in merge action event bubbling.

### Ext

- **ANSI dim escape codes guarded**: `isatty` check prevents emitting `\033[2m` sequences to non-TTY sinks (e.g. pipes, files).

### Tests

- **Async loading flaky test fix**: `test_async_result_processed_during_loop` now polls with a 2-second timeout instead of a fixed `time.sleep(0.1)`, eliminating CI race conditions.

## 1.8.8 (2026-05-08)

### Python 3.10 Migration

- **Union syntax `|`**: replace `Union[X, Y]` with `X | Y` and `Optional[X]` with `X | None` across 115 files; add `from __future__ import annotations` where needed for runtime compatibility.
- **`TypeAlias` annotations**: `ValueRef` and other generic aliases explicitly declared with `typing.TypeAlias` for Pylance/pyright compatibility.
- **`slots=True` for dataclasses**: `File`, `Commit`, `Branch` in `pigit/git/model.py` now use `__slots__` to reduce memory footprint and speed up attribute access.
- **`zip(strict=True)`**: layout resizers (`Column`, `Row`), frame renderer, and managed-repos pairing now use `strict=True` to fail fast on length mismatches.
- **`match/case` pattern matching**: replaced `isinstance` chains and key-dispatch `if/elif` ladders in `app_inspector`, `app_command_palette`, `_component_widgets`, and `app_diff`.
- **CI matrix updated**: GitHub Actions now tests Python 3.10–3.13 (dropped 3.9).

### TermUI — Reactive State System

- **`Signal` / `Computed` primitives**: reactive values with subscriber notification; `Computed` supports lazy mode (recompute on read) and reactive mode (subscribe to `deps` Signals and auto-update).
- **`ValueRef` type alias**: `T | Signal[T] | Computed[T]` for component props that accept either static or reactive data.
- **`bind_signals()` helper**: declarative subscription linking — components auto-subscribe to reactive props and refresh on changes without manual wiring.
- **`Header` reactive slots**: `left` / `center` / `right` accept `ValueRef[list[Segment]]`; auto-subscribe and re-render when underlying Signal or Computed changes.
- **`HeaderState` rewrite**: pure semantic state class backed by Signal properties and Computed segment groups; moved from `termui/` to `app_` layer.

### TermUI — Framework Architecture

- **ContextVar-based `ComponentRegistry`**: O(1) component lookup by `id`; all `Component` subclasses auto-register on `__init__` and unregister on destruction.
- **`by_id(id, expect_type)`**: type-safe component retrieval with runtime type assertion.
- **Event bubbling**: `emit()` no longer calls `parent.accept()` directly; instead it walks the parent chain via `on_event()` bubbling, with `ComponentRoot` bridging to `Application.on_event` as the central router.
- **`ActionEventType` expansion**: `goto`, `mode_changed`, `action_requested`, `selection_changed` for cross-panel communication without callback passing.
- **Relative imports**: all `pigit.termui` internal modules use `from . import palette` / `from . import keys` instead of absolute paths.

### Git Layer

- **`Repo` split into `LocalGit` + `ManagedRepos`**: removed the `Repo(LocalGit, ManagedRepos)` multi-inheritance class; `Context` now holds them separately. `LocalGit` gains `bind_path()` and default logger fallback; `ManagedRepos` uses lazy-init `_git` for internal operations.

### App

- **Diff prefix column**: dedicated column for `+`/`-`/space prefixes in DiffViewer, separated from syntax-highlighted content.
- **Branch-ref display**: improved alignment and spacing of branch reference badges in commit panel.
- **Popup focus restoration**: overlay close correctly restores focus to the previously focused panel instead of leaving focus dangling.

### Bug Fixes

- **`g ws` command not found**: `pigit/git/cmds/__init__.py` now imports all command modules (`working_tree`, `branch`, `commit`, etc.) to trigger `@command` and `alias()` registration at import time.

## 1.8.7 (2026-05-04)

### App — Commit Panel

- **Inline merge graph**: branch/merge topology is rendered as colored rails between the cursor column and the SHA. The standalone unpushed marker is folded into the commit dot's color (yellow). Lane allocation lives in `pigit/app_commit_graph.py` as a pure algorithm with unit tests.
- **Branch ref badges**: git's `%d` decoration is parsed and shown as colored badges between SHA and subject — `HEAD` sky blue, local branches grass green, remote-tracking refs magenta, tags cyan, all wrapped in orange parens. Parsed results are cached per-commit and cleared on `refresh()`.
- **Expanded view (`z`)**: toggles between compact (one-line) and expanded (`git log --graph --decorate` style) layouts. Expanded rows show `Merge:`, `Author:`, `Date:`, and the full multi-line commit body — fetched once via `git log --format=%H%x1f%B%x1e` framing so newlines survive shell parsing.

### App — Contribution Graph

- **6-level heatmap palette**: smoother 0→5 progression with logarithmic scaling so a single peak day no longer crushes lower-activity cells.
- **Glyph and spacing refinement**: middle dot (`·`) for empty cells, squares (`■`) for active cells, no column gaps inside the heatmap, label colors raised to `fg_muted` for visibility, and a 2-column left padding so content doesn't sit flush against the panel edge.
- **Summary stats panel**: when the panel is wide enough, a sidebar to the right of the heatmap shows Commits, Active, Streak, Best, and Peak counts.
- **Author commit line chart**: a stepped line chart below the heatmap plots the top 6 authors by commit count over the last 30 days. Uses rounded box-drawing corners (`╯│╭` / `╮│╰`) for smooth transitions; legend markers match the line style.

### TermUI — Reusable Graph Components

- **`HeatmapGrid`**: generic cell-color grid component with log-scale color mapping, extracted into `pigit/termui/_component_graph.py`.
- **`StepLineChart`**: generic multi-series stepped line chart with axes, grid, and legend.
- **`ContributionGraph` refactor**: ~200 lines of inline rendering removed by delegating to the two new components; remaining logic focuses on data shaping and layout.

### TermUI — Multi-Row Items

- **`ItemSelector` multi-row mode**: panels can opt into multiple terminal rows per item via `set_item_starts(starts)`. While opted in, `curr_no` tracks the ITEM index, `next` / `previous` step by items, and `describe_row` receives `item_idx` / `sub_row` keyword arguments. Legacy 1:1 panels keep the original two-positional-argument signature unchanged.
- **`cursor_row()` / `row_to_item(row)`**: helpers for translating between the visual row and the logical item under the cursor; used internally by the renderer.
- **Unified scroll math**: `_scroll_into_view()` replaces the parallel viewport bookkeeping in `next` / `previous` / `set_content`, removing the legacy / multi-row branching.

### Git Layer

- **`LocalGit.get_commit_bodies(branch, max_commits, path)`**: returns `{sha: full body}` for a branch, framed with ASCII RS (`\x1e`) record separators and US (`\x1f`) field separators so multi-line `%B` survives shell parsing.
- **`LocalGit.pull()` added**: previously referenced but undefined, causing the merge workflow's spinner to hang on `AttributeError`. The merge workflow's exception handling now distinguishes `GitError` (conflict detection) from generic `Exception` (log-only) on rollback.

### Documentation

- **TermUI README rewrite**: restructured with Mermaid diagrams (layer stacking, component tree, Segment render pipeline), Markdown link syntax replacing rST, a Public API table, a Design constraints section (7 rules for future iterations), and an Import style section.

## 1.8.6 (2026-04-30)

### TermUI — Segment Architecture

- **`Segment` dataclass replaces `(text, fg, bold)` tuples**: structured `Segment(text, fg, bg, style_flags)` with `__slots__` for memory efficiency; fg/bg support `None` to fall back to `DEFAULT_FG` / `DEFAULT_BG` at draw time.
- **Style flags bitmask**: `STYLE_BOLD`, `STYLE_DIM`, `STYLE_ITALIC`, `STYLE_UNDERLINE`, `STYLE_REVERSE` via `palette` module; `FlatCell` maps legacy `bold=True` kwarg to `style_flags |= STYLE_BOLD` for backward compatibility.
- **`draw_segments()` batch draw**: `Surface` and `_Subsurface` gain `draw_segments(row, col, segments)` for efficient multi-segment row painting without per-segment boilerplate.
- **Renderer style sequences**: `ColorAdapter.style_sequence()` emits precise SGR codes per style flags; `reset_style_sequence()` resets only style attrs (22;23;24;27m) without touching colors.
- **Unified internal imports**: all `pigit.termui` modules use `from . import palette` / `from . import keys` with qualified access (`palette.DEFAULT_FG`, `keys.KEY_ENTER`).

### App — Merge Workflow

- **One-click merge (`m`)**: initiates merge from the current branch; auto-detects conflicts and transitions to conflict-resolution mode.
- **Conflict resolution panel**: when conflicts exist, presents `ours` / `theirs` choices per file; `m` continues merge after all conflicts resolved.
- **`MERGE` badge**: Header shows merge state badge while a merge is in progress.

### App — Branch Panel

- **Rename branch (`r`)**: renames the selected branch with an `InputLine` prompt.
- **Create branch (`n`)**: creates a new branch based on the selected branch.
- **Toggle scope (`R`)**: cycles branch listing between local / remote / all.

### App — Commit Panel

- **Copy SHA (`y`)**: copies the selected commit's SHA to the system clipboard.

### App — Status Panel

- **Cute empty state**: when no changes exist, renders a checkmark art (`(_)`) instead of a blank list.

### TermUI — Focus Chain

- **Focus tracking**: `ComponentRoot` tracks the active focus chain; non-focused sibling panels render with dimmed foreground (`DEFAULT_FG_DIM`) for visual hierarchy.
- **`focus()` / `blur()` hooks**: components receive lifecycle callbacks when gaining or losing focus.

### TermUI — Overlay Context

- **`Popup` decoupled from `ComponentRoot`**: `_overlay_context` module (ContextVar-based) provides overlay host lookup; `Popup` no longer requires `ComponentRoot` MRO.
- **`dismiss_sheet()`**: module-level function to close the active sheet overlay without reaching into component internals.
- **InputLine overlay key dispatch**: `InputLine` correctly routes overlay-dismiss keys (e.g. `Esc`) while preserving text-editing behavior.

### TermUI — Renderer Fixes

- **EL0 fix**: `erase_line_to_end()` no longer clears the last character on full-screen list-picker rows when content exactly fills the terminal width.

### Palette

- **Editing delegated to `InputLine`**: branch rename and new-branch creation use `InputLine` with inline completion instead of raw tty prompts.
- **`pull` / `push` / `fetch` shortcuts**: quick-action keys in the command palette for common remote operations.

## 1.8.5 (2026-04-28)

### Diff Syntax Highlighting

- **Zero-dependency syntax highlighting in DiffViewer**: per-line regex-based tokenizer (`SyntaxTokenizer`) supports 15+ languages (Python, JavaScript/TypeScript, Go, Rust, Java/Kotlin, C/C++, Shell, Markdown, YAML, TOML, HTML/XML, CSS).
- **Language-aware keyword classification**: tokens categorized into `keyword_control`, `keyword_decl`, `keyword_storage`, `keyword_type`, `keyword_operator`, plus `string`, `number`, `comment`, `call`, `builtin`, `type` — each with dedicated palette colors.
- **Multi-line docstring / block-comment highlighting**: `compute_multiline_mask()` pre-computes which diff lines fall inside triple-quoted strings (`"""`) or `/* */` blocks, respecting hunk boundaries (`@@` resets state).
- **Hunk-header tokenization**: `@@ -old +new @@` lines split into colored segments (meta markers, line numbers, change counts).
- **Markdown inline rules**: headings, bold/italic, inline code, and links receive distinct token types.

### Performance

- **Pre-tokenize all lines**: `set_content()` computes tokens once; `_draw_diff_line()` reads from cache instead of tokenizing per frame.
- **Pre-resolve colors**: RGB colors resolved at `set_content()` time, eliminating 250–750 `resolve_color()` calls per frame.
- **Pre-compute `wcswidth`**: character widths cached alongside tokens to avoid per-frame width calculations.
- **Remove redundant background fills**: `fill_always=False` in `_render_surface`; only `+`/`-` lines (non-default BG) are re-filled.
- **Merge blank-row fills**: single `fill_rect_rgb` call replaces N individual row fills.
- **Pre-pad line numbers**: `rjust()` moved from per-frame render into `_compute_line_numbers()`.
- **Pre-compile hunk regexes**: `_HUNK_RE` and `_HUNK_RANGE_RE` as module-level compiled patterns.
- **Lazy `expandtabs`**: only called when `\t` is actually present in the line.

### Architecture

- **`resolve_color`收归 `SyntaxTokenizer`**: static method with `@lru_cache(maxsize=256)` for language-specific color overrides.
- **`_LANGUAGE_CONFIGS` 提取到独立文件**: `pigit/termui/_syntax_configs.py` (~600 lines) decouples keyword data from tokenizer logic.
- **Palette color naming**: base colors renamed to descriptive names (`PEARL`, `SLATE`, `INK`) separate from role assignments (`DEFAULT_FG`, `DEFAULT_BG`).
- **DiffViewer helpers extracted**: `_draw_tokens()` for token truncation logic, `_heatmap_entry()` for heatmap density logic.
- **Hunk navigation**: pre-computed `_hunk_indices` + `bisect` for O(log H) jump to previous/next hunk.
- **Named constants**: `SCROLL_PAGE_SIZE`, `TAB_WIDTH`, `DENSITY_*`, `BORDER_ROWS` / `BORDER_COLS` replace magic numbers.

### Imports

- **Unified `pigit.termui` public exports**: `SyntaxTokenizer`, `plain`, `Signal`, `OverlayDispatchResult` added to `__init__.__all__`.
- **Import fixes across app modules**: `app_diff.py`, `app.py`, `app_branch.py`, `app_command_palette.py` now import from `pigit.termui` instead of private submodules.

## 1.8.4 (2026-04-27)

### App

- **Inspector update logic sunk to `InspectorPanel`**: `update_from(source)` handles `(id(source), curr_no)` caching and `get_inspector_data()` dispatch; app layer deletes `_update_inspector_content()` and `_last_inspector_key` state.
- **`FlatTheme.bg_palette`**: command palette background color moved from local `_PALETTE_BG = (45, 45, 50)` into the theme system.
- **`CommitPanel._max_meta_w` initialized in `__init__`**: explicit `self._max_meta_w = 0` removes the need for defensive `getattr(..., 0)` in `describe_row`.

### TermUI

- **`LoopKwargs` TypedDict**: `Application.__init__(**loop_kwargs: Unpack[LoopKwargs])` declares the forwarded `AppEventLoop` keyword arguments for type-checker validation.
- **`Application._root` explicitly declared**: `self._root: Optional[ComponentRoot] = None` added to `__init__`.
- **Surface `draw_text_rgb` performance**: pre-computes `wcswidth` before the hot loop, ASCII fast path bypasses per-char `_char_width` calls, `_SPACER_CELL` constant avoids repeated `FlatCell("")` allocations.
- **Unused import cleanup**: removed `Callable`, `LayerKind`, `palette`, `subprocess`, and stale `TYPE_CHECKING` blocks across `app.py`, `_application.py`, `_layout.py`, `_text.py`.

### Git

- **Merge command branch completion**: `m`, `m.no`, `m.ff`, `m.squash` gain `arg_completion=CompletionType.BRANCH` for tab-completion of branch names.

### Bug Fixes

- **Event loop exception guard**: `_dispatch_semantic_string` catches non-`ExitEventLoop` exceptions in overlay handlers, binding handlers, and child `_handle_event`, preventing a single panel callback from crashing the entire TUI.
- **`exec_external` decoupled via `ContextVar`**: `pigit.termui._session_context` provides `exec_external()` without requiring `Application` inheritance; `Session.__enter__/__exit__` correctly set/reset the context token.
- **`GitError` exception contract**: `checkout_branch` raises `GitError` instead of returning a string; callers use `try/except` with `show_toast` for user-facing errors.
- **`ItemSelector.previous` copy-paste fix**: removed the impossible `tmp >= len(self.content)` condition carried over from `next()`.

### Tests

- **`test_advanced_features` import path**: corrected `app_palette` → `app_command_palette`.

## 1.8.3 (2026-04-27)

### App

- **StatusPanel `C` key**: opens `$EDITOR` via `Application.exec_external` (TUI suspends/resumes around the editor session); checks for staged changes before launching.
- **Header branch name refresh**: `Signal[str]` drives branch name updates; `BranchPanel` writes the signal on successful checkout so the header updates immediately without waiting for a full re-render cycle.
- **`_PigitWidgets` dataclass**: consolidates 11 `Optional` widget fields in `PigitApplication.__init__` into a single dataclass with a `_w` property for non-null access.
- **Panel constructor cleanup**: removed unused `x`, `y`, `size`, `content`, `repo_path`, `repo_conf` parameters from `StatusPanel`, `BranchPanel`, and `CommitPanel`.
- **`CommitViewMode` enum**: replaces string `"list"` / `"river"` with `CommitViewMode.LIST` / `CommitViewMode.HEATMAP`.
- **`rel_time_cache`**: panel-owned `dict[str, str]` cache replaces mutation of `commit._rel_time` on model objects.
- **Inspector data objects**: `FileInfo`, `BranchInfo`, `CommitInfo` dataclasses replace the `isinstance` chain in inspector dispatch.
- **`ContributionGraph.render_into`**: public entry point so `CommitPanel` no longer calls the private `_render_surface` across classes.
- **`_draw_diff_line` helper**: deduplicates the per-line rendering logic shared between `DiffViewer._render_surface` (bordered) and `_render_surface_borderless`.
- **`app_palette` renamed to `app_command_palette`** with defensive checks.

### TermUI

- **Popup handler caching**: `Popup` pre-resolves `self` and child binding handlers in `__init__`, avoiding `resolve_key_handlers_merged` on every keypress.
- **`Application.BINDINGS` type annotation**: `Optional[BindingsList]` replaces untyped `= None`.
- **`BindingError` and `keys` exported**: added to `pigit.termui.__init__.__all__`.
- **`before_mouse_event` hook**: `AppEventLoop` exposes `before_mouse_event(event)` for subclass overrides.
- **Removed dead `LayoutEngine` Protocol**: no implementations existed; deleted from `_layout.py` and `_component_base.py`.
- **`Component.resize()` cleanup**: removed misleading `for child in self.children: child.resize(size)` propagation; layout containers (`Column`, `Row`, `TabView`) handle their own child sizing.
- **RGB migration completed**: all draw calls migrated to `*_rgb` methods; legacy ANSI draw methods removed from `Surface` and callers.
- **`describe_row` API**: `ItemSelector` subclasses declare row content declaratively as `(left, main, right)` segment tuples; base class handles truncation and alignment.
- **Color constants extracted**: `DEFAULT_BG`, `DEFAULT_FG`, etc. moved to `palette` module.
- **`fresh()` → `refresh()`**, `ActionLiteral` → `ActionEventType`.
- **ANSI sequence fix**: corrected 256-color and 16-color mode SGR sequences.

### Git

- **`load_status()` decoupled from rendering**: removed `max_width`, `ident`, `plain`, `icon` parameters; returns pure `File` data without width-dependent formatting.

### Renderer

- **Erase line tail on full-screen clear**: after `clear_screen()`, each written row is followed by `erase_line_to_end()` to prevent stale content from lingering on the right side when terminal width increases.

### Diff

- **CRLF handling**: strip `\r` before `expandtabs(8)` to prevent carriage returns from resetting the cursor mid-line.

### Docs

- **TermUI docstrings**: added to public classes and methods.
- **README picker note**: `_picker.py` documented as building-blocks only; `SearchableListPicker` not yet provided.
- **README section order**: Interaction moved before Commands.

### CI

- **Workflow filename**: `ci.yml` → `ci.yaml` to match PyPI trusted publisher requirements.

## 1.8.2 (2026-04-26)

### TermUI — Component model & layout

- **`Component.children` unified to `Sequence[Component]`**: removed dict-based children API and internal splits (`_child_list`, `_children`); `notify()` and `resize()` iterate `self.children` directly.
- **`LazyLoadMixin` inlined into `ItemSelector`**: activated via `lazy_load=True` parameter; deleted `_component_mixins.py`.
- **Local coordinates in `Column`/`Row`**: fixed double-offsetting bug where nested layouts applied global coordinates instead of local; `layout_flex` extracted to `_layout.py`.

### TermUI — Chrome & Header

- **`AppHeader` extracted to generic `Header`**: supports left/center/right slots and `on_refresh` callback for dynamic content assembly.
- **Badge system refactored**: `get_badge()` / `show_badge()` via `_overlay_context` (ContextVar-based); removed `on_badge` callback.
- **Dynamic footer help**: `AppFooter` collects entries from active panel's `get_help_entries()` instead of hard-coding.

### TermUI — Overlay system

- **`OverlayClientMixin` replaced by `_overlay_context`**: ContextVar-based overlay host lookup eliminates mixin MRO complexity.
- **`Popup.toggle()` calls `on_before_show()`**: opening a popup now triggers the child's `on_before_show()` hook before `show()`.

### App — Panel improvements

- **`StatusPanel` visual mode**: `v` toggles visual selection, `s` toggles scroll-select, `Space` toggles individual selection; batch actions (`a` stage, `d` discard, `i` ignore) operate on selected files.
- **`Repo` dependency injection**: `PigitApplication` and panels receive `Repo` via constructor, eliminating import-time side effects.
- **`relative_time` caching in `CommitPanel`**: `refresh()` computes once per commit into `commit._rel_time`; `relative_time()` decorated with `@lru_cache(maxsize=256)`.
- **Panel render comments**: `_render_surface` methods in `StatusPanel`, `BranchPanel`, `CommitPanel` now document layout intent and coordinate calculations.
- **`InputLine` block cursor**: physical cursor rendered as filled block; `set_content` scroll-reset bug fixed.
- **`StatusPanel` `C` key**: opens `$EDITOR` for git commit.

### TermUI — Error handling

- **`ComponentRoot.destroy()`**: bare `except Exception: pass` replaced with explicit `(RuntimeError, ValueError)` catch and error logging.
- **`AppEventLoop._dispatch_semantic_string()`**: key handler exceptions no longer swallow `ExitEventLoop`; explicit re-raise before generic catch.

### HelpPanel

- **Grouped display**: entries organized by panel title (`get_help_title()`); bold headers, blue keys (`THEME.accent_blue`), aligned descriptions.
- **`refresh_entries_from_source`**: renamed from `merge_help_entries_from_host_children`; auto-refreshes via `on_before_show()` before open.

### Fixes

- **`git show`**: omits empty `file_name` argument.
- **`TabView` panel switch**: clears renderer cache to prevent ghost content.

## 1.8.1 (2026-04-21)

### TermUI — InputLine enhancements & real cursor

- **InputLine widget**: added `on_submit`, `on_cancel`, `candidate_provider`, `set_prompt`, `set_candidate_provider`.
- **Inline Tab completion**: `Tab` opens candidate list, `Tab`/`Shift+Tab` navigates forward/backward, `↑`/`↓` also navigates; matched prefix stays normal, suffix shown dim (`\033[2m`); `Enter` confirms candidate without submitting; `Esc` restores original input.
- **Real terminal cursor**: `Renderer.set_cursor(row, col)` sets physical cursor position; components call it from `_render_surface`; cursor state cached to avoid redundant ANSI escapes per frame.
- **Magic key strings replaced**: `InputLine.on_key` uses constants from `keys.py` (`KEY_ENTER`, `KEY_ESC`, `KEY_TAB`, `KEY_SHIFT_TAB`, etc.).

### TermUI — Picker architecture: delete PickerAppMixin, eliminate sync blocking I/O

- **Deleted `PickerAppMixin`**: implicit-contract anti-pattern removed; filter/status logic inlined into `_CmdPickerApp` and `_RepoCdPickerApp`.
- **Parameter input via event loop**: `PickerMode.PARAM_INPUT` added; command arguments now collected through `InputLine` inside the event loop instead of synchronous blocking `read_line_with_completion` / `read_line_cancellable`.
- **Deleted `read_line_with_completion` / `read_line_cancellable`**: ~400 lines of raw cbreak line-editing code removed from `tty_io.py` — these were architecture leaks bypassing the event-driven model.
- **Deleted `ArgumentPrompter`** and its tests: no longer needed after param-input migration.
- **`_apply_filter` short-circuit**: skips rebuild when filter needle is unchanged.

### TermUI — Container consolidation & legacy cleanup

- **Deleted `LayoutContainer`**: zero production usage, superseded by `Column`.
- **`TabView` moved to `_component_layouts.py`**: it is a layout component, belongs with `Column`.
- **Deleted `_component_containers.py`**: empty after `LayoutContainer` removal and `TabView` migration.
- **`picker_layout.py` cleaned up**: removed `truncate_visual`, `normalize_filter_text`, `footer_status_line`, `filter_input_line` (no longer used by Component-based picker).

### TermUI — Efficiency fixes

- **Per-frame allocations**: eliminated redundant list slice allocations in `ItemSelector` and `LineTextBrowser`.
- **InputLine.set_value no-op guard**: avoids redundant callbacks when value is unchanged.
- **Cached renderer/terminal lookups**: `get_renderer_strict()` and `terminal_size()` cached in picker hot paths.

### Fixes

- **CI stability**: `test_loop_string_dispatch_calls_hooks_with_outcome` uses `RuntimeError("stop")` instead of `KeyboardInterrupt` to exit mock event loops (prevents pytest from interpreting it as external SIGINT).

## 1.8.0 (2026-04-18)

### TermUI — Rendering architecture overhaul

- **Surface / Cell intermediate layer**: declarative 2-D character buffer replaces direct ANSI emission; `Surface.draw_text`, `draw_row`, `draw_box`, `subsurface` APIs with CJK wide-character and ANSI SGR sequence support.
- **Incremental rendering**: `Renderer.render_surface()` uses row-level diff against previous frame, falling back to full clear on resize.
- **Box-drawing primitives**: `BoxFrame` in `frame_primitives.py` with `draw_onto` / `draw_content` APIs; replaces legacy `_build_bordered_frame`.
- **`_render_surface()` protocol**: all components migrated from `_render()` legacy path; `Popup`, `AlertDialogBody`, `HelpPanel`, `LineTextBrowser`, `ItemSelector`, `SearchableListPicker` now draw to `Surface`.

### TermUI — Component tree refactor

- **`Container` replaced by `TabView` and `LayoutContainer`**: `TabView` for tabbed component stacks (single active child); `LayoutContainer` for layout-engine driven multi-child rendering.
- **`Application` facade**: `PigitApplication(Application)` replaces `GitTuiRoot(OverlayHostMixin, Container)`; `Application.run()` composes `ComponentRoot` + `_ApplicationEventLoop`.
- **`ComponentRoot` + `LayerStack`**: `OverlayHostMixin` removed; overlay state managed by `LayerStack` with `LayerKind` (`NONE` / `MODAL` / `TOAST` / `SHEET`).
- **`Subsurface` layout**: components render into clipped proxies of parent `Surface` for nested layout regions.

### TermUI — Fixes

- **Alert drift**: `AlertDialogBody._needs_rebuild` invalidation prevents stale frame geometry after resize or message change.
- **StatusPanel refresh**: correct refresh after discarding the last file in a list.
- **Popup resize**: side-attached popups resized before render when geometry differs from terminal.
- **ANSI SGR in `Surface.draw_text`**: inline color sequences parsed and stored per-cell as `Cell.style`.

### Command system — complete rewrite (BREAKING)

- **`cmd_new` promoted to `cmd`**: the old `pigit cmd` system (`GitProxy`, `cmd_builtin`, `cmd_func`, `cmd_catalog`, `cmd_proxy`, `shell_mode`) has been completely removed. `pigit cmd` now maps directly to the new system powered by `GitCommandNew`.
- **`pigit/cmds/` package**: modular command definitions with decorators, models, registry, resolver, security validators, and config loader. Commands organized by domain: `branch.py`, `commit.py`, `history.py`, `index.py`, `merge.py`, `push_pull.py`, `rebase.py`, `remote.py`, `settings.py`, `submodule.py`, `working_tree.py`, `conflict.py`.
- **`--pick` as default**: `pigit cmd` with no arguments now launches the interactive picker; falls back to help when no TTY.
- **`pall` parallel command**: `pall` runs git commands in parallel across managed repos via `cmd_new`.
- **Shell completion updated**: bash/zsh/fish completion scripts now serve `cmd_new` commands under the `cmd` namespace.
- **`g` shortcut preserved**: continues to work since it prefixes `cmd`, which now resolves to the new system.
- **Legacy backup**: `cmd_builtin.py` backed up to `docs/cmd_builtin_legacy.py` for reference.
- **Git command picker UX**: `SearchableListPicker` with real-time preview pane, tab-completion via `read_line_with_completion`, and alt-screen handoff so picked command output is visible.
- **Internal decoupling**: `tty_io` decoupled from `cmdparse`; picker internals split into `_picker_prompt.py`, `_picker_sorter.py`, `_completion.py`.

### Tests

- Expanded termui test coverage: `Toast`, `Sheet`, `HelpPanel`, `Popup`, `AlertDialogBody`, `LayerStack`, `KeyboardInput`, `ComponentRoot` pop-layer lifecycle.
- **Removed completion script generation** from docs (shell completion scripts managed separately).

## 1.7.8 (2026-04-03)

### TermUI — overlay and bindings

- **Single modal slot**: `OverlayHostMixin` + `OverlayKind` / `OverlayDispatchResult` / `OverlaySurface`; `OverlayController` forwards keys to the active shell’s `dispatch_overlay_key` (exceptions → `CLOSED_AFTER_ERROR` + host cleanup).
- **Event loop**: `window resize` before overlay routing; while `has_overlay_open()`, keys use `try_dispatch_overlay` only (main tree does not receive them). `KeyDispatchOutcome` includes `overlay_explicit`, `overlay_implicit`, `overlay_drop`, `overlay_closed_after_error`. `_loop` split into `_dispatch_semantic_string`, `_dispatch_while_overlay_open`, `_dispatch_while_overlay_closed`.
- **`Popup`**: optional `session_owner`; `_resolved_overlay_host()` uses `nearest_overlay_host()` or treats the owner as host when it already has overlay APIs. No constructor restriction on child type; implicit toggle keys come from the child class’s `TOGGLE_HELP_SEMANTIC_KEYS`. Renderer for side-attached shells is applied in `_render` via `_sync_renderer_from_session_owner` (walk `session_owner` / `parent`); removed `AppEventLoop._bind_side_overlay_components`.
- **`AlertDialog`**: same `session_owner` pattern via base `Popup`; ESC / confirm flow unchanged at the API level.
- **`HelpPanel`**: `refresh_entries_from_source` aggregates `get_help_entries()` from `entries_source.children` into the panel (replaces the old `populate_*` name).
- **Bindings**: `bind_keys` + class `BINDINGS` merged in `resolve_key_handlers_merged` / `list_bindings`; duplicate keys to the same target deduped; conflicts raise `BindingError` with `semantic_key`, `first_target`, `second_target`, `owner_class_name`.
- **Text**: `sanitize_for_display` for safe overlay strings.
- **Exports** (`pigit.termui.__all__`): among others `AlertDialog`, `Popup`, `HelpPanel`, `HelpEntry`, `OverlayHostMixin`, `OverlayKind`, `OverlayDispatchResult`, `OverlaySurface`, `bind_keys`, `BindingError`, `list_bindings`, `sanitize_for_display`.

### Git TUI (`pigit.app`)

- **`GitTuiRoot`**: one overlay slot (help `Popup` vs `AlertDialog`); `?` toggles help; help rows refreshed via `HelpPanel.refresh_entries_from_source` before open.
- **`StatusPanel._check_via_alert`**: after confirm, **`refresh()`** reloads status and the cursor is clamped so the list updates on the same frame as the closing dialog (no extra keypress).

## 1.7.7 (2026-03-29)

- **Breaking (CLI pickers / termui)**
  - Removed `pigit.termui.scenes` (and `run_list_picker`). Full-screen pickers use **`AppEventLoop`** + **`SearchableListPicker`** only.
  - **Types / helpers**: `PickerRow`, `PICK_EXIT_CTRL_C`, `apply_picker_filter` → `from pigit.termui.component_list_picker import …`
  - **`repo cd --pick` glue** → `pigit.git.repo_cd_picker` (`run_repo_cd_picker`, `EMPTY_MANAGED_REPOS_MSG`, `REPO_CD_NO_TTY_MSG`, …).
  - **`pigit cmd --pick` / `repo cd --pick`**: require a real TTY; no headless or fake-input test harness in product code.
- **Migration (copy-paste)**:
  ```text
  # Old (removed)
  from pigit.termui.scenes.list_picker import run_list_picker, PickerRow

  # New — data / component
  from pigit.termui.component_list_picker import PickerRow, PICK_EXIT_CTRL_C, apply_picker_filter

  # New — product entrypoints stay in git
  from pigit.git.cmd_picker import run_command_picker
  from pigit.git.repo_cd_picker import run_repo_cd_picker, EMPTY_MANAGED_REPOS_MSG
  ```
- **Internal**: `pigit.termui.picker_event_loop.PickerAppEventLoop` (pickers run only inside a real TTY `Session`), `Renderer.draw_absolute_row` / `erase_line_to_end`; `ExitEventLoop` carries optional `exit_code` / `result_message`; `AppEventLoop.quit(..., exit_code=, result_message=)`.

## 1.7.6 (2026-03-29)

- **Internal TUI** (`docs/technical_termui_event_loop_components_phase1.md`): Centralized `BINDINGS` resolution in `pigit.termui.bindings.resolve_key_handlers`; `Component` and `AppEventLoop` store `Dict[str, Callable]` as `_key_handlers` (construction-time errors for bad string targets). `ItemSelector` no longer duplicates a separate `event_map`.
- **Internal**: Removed process-wide `NAME` uniqueness (`_NamespaceComp`); `NAME` remains required and non-empty; routing stays keyed by `Container.children` and `emit("goto", ...)`.
- **`AppEventLoop`**: Optional hooks `before_dispatch_key` / `after_dispatch_key` with `KeyDispatchOutcome` (`"binding"` | `"resize"` | `"child"`) on string-key dispatch only; default `PanelContainer` behavior unchanged (`Container.key_routing="child_first"`).
- **Tests**: `tests/tui/test_termui_bindings.py`; extended event-loop and container coverage for hooks, callable bindings, and `key_routing`.

## 1.7.5 (2026-03-29)

- **Breaking (internal TUI)**: `AppEventLoop` always runs inside `pigit.termui.session.Session` with `TermuiInputBridge` + `KeyboardInput` when `input_handle` is omitted. Removed `use_termui_keyboard`, default `PosixInput` / `pigit.termui.legacy_input`, and the non-session `renderer_for_stdout` path.
- **Internal**: `AppEventLoop._run_impl` uses `logging` (`PIGIT.pigit.termui.event_loop`): `ExitEventLoop` → debug line; `KeyboardInterrupt` / `EOFError` silent after `stop()`; other exceptions → `logging.exception` (no stdout traceback prints).
- **Extensions**: Custom `InputTerminal` implementations may still emit legacy 4-tuple mouse events; they are ignored via `pigit.termui.keys.is_mouse_event` (same shape as before). String semantic keys remain the supported contract for `KeyboardInput` / `TermuiInputBridge`.
- **Other**: `Renderer` is only constructed from a live `Session`; `TermuiInputBridge.set_input_timeouts` rejects non-finite or negative values. List picker test hook mapping renamed to `_raw_tty_char_to_semantic`.

## 1.7.4 (2026-03-27)

- **Breaking**: Removed legacy packages `pigit.tui` and `pigit.interactive`. Terminal UI lives under `pigit.termui` only.
- **Migration**:
  - `pigit.tui.components` / `pigit.tui.event_loop` → `pigit.termui.components` / `pigit.termui.event_loop` (class `EventLoop` renamed to `AppEventLoop`).
  - `pigit.tui.utils` (`get_width`, `plain`) → `pigit.termui.text` (same symbols).
  - `pigit.tui.input` → `pigit.termui.legacy_input` (`PosixInput` and helpers).
  - `pigit.interactive.list_picker` / `repo_cd` / layout / tty helpers → `pigit.termui.scenes.list_picker`, `pigit.termui.scenes.repo_cd`, `pigit.termui.picker_layout`, `pigit.termui.tty_io`.
- **Implementation**: `Renderer.draw_panel` replaces static `Render.draw`; `AppEventLoop` injects a single `Renderer` into the component tree. `get_width` / `plain` are implemented in `termui/text.py` + `termui/wcwidth_table.py`.

## 1.7.3 (2026-03-26)
- **Unified term UI (`pigit.termui`)**: Session, Renderer, KeyboardInput (semantic keys), list picker on `Session` + `KeyboardInput`, optional `--pick-alt-screen` for `pigit cmd` / `pigit repo cd --pick`.
- **Main TUI (`App`)**: `EventLoop(..., use_termui_keyboard=True)` runs inside `pigit.termui.session.Session` with `TermuiInputBridge` over `KeyboardInput` (legacy `PosixInput` remains the default for `EventLoop` when the flag is off).
- **Deprecation (P3)**: Importing `pigit.interactive` emits a one-time `DeprecationWarning` directing new code to `pigit.termui`. The `pigit.tui` package is documented as legacy (no runtime warning) because `pigit.termui.text` still imports `pigit.tui.utils` for a single `get_width` / `plain` implementation.

## 1.7.2 (2026-03-23)
- Update `.gitignore` template

## 1.7.1 (2026-03-23)
- Rename git modules: `_cmd_func.py` → `cmd_func.py`, `proxy.py` → `cmd_proxy.py`, `_cmds.py` → `cmd_builtin.py` (public re-exports in `pigit.git` unchanged).
- **CLI (`pigit cmd`) discoverability**: `-l`/`--list` replaces the old full-table `-s`; `-s`/`--search <query>` adds case-insensitive substring search; `-p`/`--pick` adds a built-in TTY picker (j/k, Enter, `/` filter, q); `-t`/`--type` merges “list types” and “list by type” (`-t` vs `-t Branch`). Friendly errors and `-h` epilog point to the new flags. `GitProxy` lists/search/pick share `CommandEntry` via `cmd_catalog.py`; `extra_cmds` rows show an `[extra]` prefix in list/search/pick output.
- Optimize load_status cache: use stat tuple of .git/index/HEAD/MERGE_HEAD as signature (no watchdog/FSEvents), merge repeated calls via _LOAD_STATUS_CACHE_TTL (0.3s), skip cache for worktree with gitdir:.
- Improve add_repos performance: change exist_paths to set (O(1) member detection), keep confirm_repo call for each path.
- TuiHandler takes over first-launch guidance + App().run(), preprocess() handles Windows unsupported branches; RepoCommandHandler has no inheritance with BaseHandler; top-level pigit still processes report/config/count/complete parameters.
- Adjust ExecutorFactory: LocalExecutor uses multiple inheritance (Executor + ExecutorStrategy) to keep exec/exec_parallel behavior consistent; add reset() fixture for ExecutorFactory in unit tests to avoid singleton pollution.
- Optimize PigitContext: keep ExecutorFactory.get() logic unchanged to avoid test semantic conflicts; Config remains Singleton; repo_handler is retained as compatible alias for app_ctx.repo.
- Evolve multi-repo parallelism: ManagedRepos uses exec_parallel(..., max_concurrent=…) based on asyncio; map PIGIT_REPO_MAX_WORKERS to max_concurrent (default 4).
- Optimize streaming log & ItemSelector viewport: parse git log incrementally via exec_stream; fix j/k navigation error in BranchPanel/CommitPanel by using set_content.
- Implement progressive TUI: GitPanelLazyResizeMixin optimizes Component.resize logic; PanelContainer.switch_child ensures tab data refresh; no background thread async git to avoid rendering race.

## v1.7.0 (2024-05-15)
- Fix command completion generate multi key.
- Use `eval "$(pigit --complete zsh)"` to take effect manually command completion.
- Adjust generate way of '.gitignore', and more faster.
- Improve code counter and improve operating speed.
- Refactor the structure of TUI model, support better experience.
- Add `repo cd` to quickly jump to managed repos.

## v1.6.1 (2023-01-25)
- Use config control file icon in tui mode.

## v1.6.0 (2022-08-22)
- Show file icon in tui mode.
- Use new dependencies -- `plenty`(render).
- Independent render part, which is convenient for maintenance.

## v1.5.2 (2022-04-27)
- Fix parameter typing of Python3.8
- Fix `repo ll` command  error, when has invalid repo path.
- Fix tui mode bugs when removing all new files or modifications from the bottom up.
- Improve the shell mode.
- Improve some inner util methods.
- Improve `Console.echo()` support object.
- Improve the way of custom command, remove `type` field.
- Add `cmdparse` that support building the command line through the decorator.
- Add `gitlib` that package the operating instructions for Git.

## v1.5.1 (2022-03-24)
- Support using pigit like a normal third-module.
- Fixed bug of tui mode.
- Improve pigit code structure.
- Improve code counter output.
- New rendering module.
- Update style, support background color.
- Beautify the repo option output.

## v1.5.0 (2022-02-26)
- Refactor code, split sub-command of usage.
- Refactor shell completion.
- Refactor args parser.
- Feat function, add `repo` option.
- Feat function, add `open` option.
- Fix color error of print original git command.
- Fix some logic bug of TUI.
- Fix can't process chinese error of TUI.
- Update config.
- Remove useless function: `tomato`.

## v1.3.6 (2022-02-10)
- Console add `--alias` command.
- Interaction mode add ignore fuc.
- Add new short git command about submodule.
- Update log info more clear.

## v1.3.5 (2022-01-15)
- Refactor part of code.
- Fix `ue` command about setting global user and email.
- Fix `--create-config` command when don't have config.

## v1.3.4 (2021-12-26)
- Split TUI module.
- Refactor interaction mode.
- Add branch model of interaction.

## v1.3.3 (2021-11-05)
- Optimize CodeCounter.
- Refactor shell completion.
- Dep update to Python3.8
- Optimize shell mode.

## v1.3.2 (2021-10-11)
- Fix table class for chinese and color.
- Fix get repo path error when in submodule repo.
- Adjust the command line parameters, `pigit -h` to view.
- Simple interactive interface support commit part.

## v1.3.1 (2021-09-28)
- Add new git short command (submodule).
- Add new config option.
- Add table class.
- Improve code logic and format.

## v1.3.0 (2021-09-09)
- Not continue support Python2.
- Update config and config template.
- Improve code counter running speed.
- Code counter output support icon.
- Fix color command error.
- Add simple shell mode.

## v1.0.9 (2021-08-24)
- Update owned commands.
- Supported interaction of windows.
- Improved CodeCounter.
- Fixed some error.
- Update documents.

## v1.0.8 (2021-08-18)
- Split package.
- Fixed shell completion.
- Allow setting custom cmds.

## v1.0.7 (2021-08-11)
- Refactor config.
- Compat with python2 of interactive mode.
- Add delete and editor in interactive.

## v1.0.6 (2021-08-08)
- Rename project, pygittools -> pigit
- Added configuration.
- Added interactive file tree operation.
- Allowed some command combined use, like: `-if`.
- Optimized ignore matching algorithm of CodeCounter.
- Increase the output mode of CodeCounter. [table, simple]
- Refactor Git command processor.
- Refactor Completion, support fish shell.
- Fix emoji error on windows.

## v1.0.4 (2021-08-04)
- Optimized recommendation algorithm.
- Optimize the output of CodeCounter results.
- Repair CodeCounter matching rule.
- Compatible with windows.

## v1.0.3 (2021-08-02)
- Support code statistics.
- Support command correction.
- Update completion.

## v1.0.2 (2021-07-30)
- Add debug mode.
- Update completion function.
- Support create `.gitignore` template according to given type.
- Show runtime.
- Improve print, more color and beautiful.
- Fix color compatibility with python2.

## v1.0.1 (2021-07-28)
- Support quick view of GIT config
- Support to display warehouse information
- Improve description.
- Improve help message.

## v1.0.0 (2021-07-20)
- Fist release.
- Support Python2.7 and Python3.
- Can use short git command.
- Support shell complete.
- Auto check git version.
