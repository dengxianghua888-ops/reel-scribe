<div align="center">

![Reel Scribe: video editing skills for AI agents](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/banner.jpg)

### Let your AI agent edit video like an editor

Read the footage · decide how to tell it · cut, caption, mix, frame and grade step by step · change exactly what you ask, in plain words

[![GitHub stars](https://img.shields.io/github/stars/dengxianghua888-ops/reel-scribe?style=flat&color=ff9b52)](https://github.com/dengxianghua888-ops/reel-scribe/stargazers)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](docs/local-setup.md)
[![MCP](https://img.shields.io/badge/MCP-stdio-6f42c1)](docs/local-setup.md)
[![M8ven Score](https://m8ven.ai/badge/mcp/dengxianghua888-ops-douyin-film-recap-vpiziq?v=cba82ac0fa1d95c3c8c2b6d37a6390ec)](https://m8ven.ai/mcp/dengxianghua888-ops-douyin-film-recap-vpiziq?s=readme)

[简体中文](README.md) · **English**

[What it can edit](#-what-it-can-edit) · [Showcase](#-showcase) · [Capabilities](#-capabilities) · [Quick start](#-quick-start) · [Film recaps](workflows/raven-film-recap/SKILL.md)

![Capability map: one sentence goes through 17 scenario workflows, 580 storytelling cards and 52 atomic operations and becomes a video you can safely revise](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/overview.jpg)

</div>

## ✨ Why Reel Scribe

**Reel Scribe (影述)** is a video editing skill library for AI agents. It turns an editor's know-how into workflows, storytelling styles and operations an agent can run: cut talking-head videos, make film recaps, shape interviews, edit vlogs, ship versions for every platform. Hand it over in one sentence.

- 🎬 **Editing judgment, not just filters**
  - 17 scenario workflows encode the decisions themselves: keep the argument and the pauses in a talk, protect the reveal order in a thriller recap, let viewers keep up with a tutorial.
  - The agent understands the footage and proposes a plan before it touches anything.
- 🎭 **Same footage, many ways to tell it**
  - 580 style cards cover 16 kinds of content. Each says what footage it suits, how to build, what to avoid and how to tell it worked.
  - Not sure? Ask the agent for a few directions first, then pick one.
- 🗣️ **Revise the way you talk**
  - "Shorter", "warmer", "keep this caption", "don't touch the last shot" become reproducible parameters and explicit edit scopes.
  - Change one thing without disturbing the parts you already like.
- ✅ **Every step can be checked**
  - Every run leaves a receipt, and rendered Works are read back to check frames and protected ranges.
  - Every version is recorded, so you can always step back.
- 🔌 **Your agent, your tools**
  - Works with Claude Code, Codex and any agent that can read local files.
  - Plug in your own MCP servers, CLIs or editors, or use the bundled local executor (FFmpeg + Python).

## 🎬 Say it once, the agent gets to work

![Example: one request and the six workflow steps the agent runs](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/workflow.jpg)

Describe what you want and what must not change. The agent picks the matching workflow: it inspects the footage, plans the cut, calls the operations one by one and reads the result back. If you only want the plan first, stop at the analysis.

## 🧭 What it can edit

17 workflows in four groups, by what you want to do. Each name links to the full method (in Chinese).

### Make it clear

| Scenario | You can say | What the agent watches |
|---|---|---|
| [Talks and explainers](workflows/raven-speech-edit/SKILL.md) | "Cut it to three minutes, keep the argument" | Removes slips and repeats; keeps the argument, its limits and natural pauses |
| [Interviews and multicam](workflows/raven-interview-multicam/SKILL.md) | "Sync the three cameras and cut to whoever speaks" | Question and answer, camera sync, reaction shots |
| [Courses and meetings](workflows/raven-course-meeting/SKILL.md) | "Turn this two-hour class into ten minutes" | What must be learned first, and who said what |
| [Software tutorials](workflows/raven-software-tutorial/SKILL.md) | "Make this recording easy for a beginner to follow" | Complete steps, clear focus, visible results |

### Tell the story

| Scenario | You can say | What the agent watches |
|---|---|---|
| [Film and series recaps](workflows/raven-film-recap/SKILL.md) | "Make it a thriller recap, no spoilers yet" | Characters and causality, reveal order, key scenes, narration vs. original sound |
| [Original short drama](workflows/raven-drama-production/SKILL.md) | "Write three episodes, then storyboard them" | Character goals, state across scenes, storyboards, targeted fixes |
| [Documentary](workflows/raven-documentary-story/SKILL.md) | "Tell this story from the interviews and archives" | Keeps facts, quotes and opinions apart, each with a source |
| [Vlog and travel](workflows/raven-vlog-journey/SKILL.md) | "Turn three days of footage into one short film" | Point of view, route and how the experience changes, not a scenery reel |

### Make it hit

| Scenario | You can say | What the agent watches |
|---|---|---|
| [Event highlights](workflows/raven-event-highlights/SKILL.md) | "Find five highlights in this match" | Setup, action and outcome together, not just the loudest moments |
| [Music montage](workflows/raven-music-montage/SKILL.md) | "Cut to this song and let the chorus explode" | Song structure, visual motifs and emotional shape |
| [Commerce stories](workflows/raven-commerce-story/SKILL.md) | "Show why this cup is good in 30 seconds" | Result first, claims backed by evidence, no exaggeration |
| [Script to video](workflows/raven-script-generation/SKILL.md) | "Make a short from this article and these images" | How the text maps to shots, and continuity between them |

### Revise and ship

| Scenario | You can say | What the agent watches |
|---|---|---|
| [Local revision](workflows/raven-local-revision/SKILL.md) | "Fix the last caption, touch nothing else" | Changes only what you name; your manual edits stay |
| [Pacing](workflows/raven-pacing-restructure/SKILL.md) | "The middle drags, tighten it" | Where to speed up and where to hold, without hurting words or causality |
| [Reference style](workflows/raven-reference-style/SKILL.md) | "Use this video's rhythm, not its captions" | Takes the reference apart and moves over only what you chose |
| [Multi-platform versions](workflows/raven-multiplatform-batch/SKILL.md) | "Give me a vertical and a square version" | Every version tells the whole story, with framing and captions redone |
| [Localization](workflows/raven-localization/SKILL.md) | "Add English subtitles" | Faithful meaning, consistent terms, captions you have time to read |

## 🎨 Showcase

### Cutting a talk

![Example: a spoken passage with fillers, a false start and a long pause struck out, and the qualifier kept](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/speech.jpg)

Fillers, false starts and overlong pauses go. A limit like "this only holds for beginners" stays, because the meaning changes without it. Cuts follow word-level timing, and in and out points are checked against the sound first, so words are not chopped in half. (The text in the picture is an example.)

### "Don't touch" means untouched

![A real revision: the second shot is shorter, the last caption is new, the other shots are unchanged](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/revision.jpg)

A real run: only the second shot was shortened and only the last caption was replaced. Everything not named stayed as it was, and those shots line up frame by frame. The change is saved as version 2; version 1 is still there to go back to.

### One video, every aspect ratio

![The same shot in 16:9, 9:16, 4:5 and 1:1](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/versions.jpg)

The agent looks at the picture and sets the crop so the subject stays in frame, instead of always cropping the center. Each version can be edited on its own or exported in a batch; a failed batch can resume without redoing what is finished.

### Another way to tell it

The same footage becomes a different video when it is told differently. Take the "crisp argument" card for talks:

| On the card | What it says |
|---|---|
| When to use it | One clear claim with enough evidence; you want it shorter and allow restructuring |
| How it builds | Limited claim → evidence → concrete example → boundary → conclusion |
| What to avoid | Keeping only the punchlines and dropping the limits, which overstates the claim |
| How to tell it worked | Viewers can repeat the claim and when it applies |

There are 580 cards like this in 16 categories, including talks, interviews, recaps, documentary, commerce, montage, vlogs and tutorials. See [styles/](styles/) (in Chinese).

### Chinese captions

![A frame with burned-in Chinese captions](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/captions.jpg)

Font, size, color, margins and safe area follow the parameters, and the font file is bound by hash. Caption timing can come from transcription, alignment or a script. Revising a caption changes only that line.

### Color, texture and Log

![Demo: captions, grading by sentence, film texture, camera Log conversion, one look across shots](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/showcase.webp)

▶ [Watch the HD demo](https://github.com/dengxianghua888-ops/reel-scribe/blob/main/docs/assets/readme/en/showcase.mp4) · every effect in it was made by the library's own operations

**Grade by sentence**

![Before and after grading: portrait shot](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/grade.jpg)

Phrases like "warmer", "a bit more contrast" and "richer color" map through a fixed table to white balance, curves and saturation, and each direction is checked.

- Grade layers stack and can be undone one at a time.
- Exposure, white balance, ASC CDL, curves, HSL, highlight roll-off and LUTs are supported.
- Style cards carry parameter templates and limits, so a grade can't run away.

**Film texture**

![Film texture before and after: halation, grain and vignette on welding sparks](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/texture.jpg)

Halation appears only on highlights (watch the glow around the sparks), grain is seeded and reproducible, and the vignette can be switched on and off on its own. All three can live in a Work and render together with the grade.

**Camera Log, back to normal**

![S-Log3 as shot next to the converted Rec.709 picture](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/log.jpg)

Flat Log footage converts straight to a standard picture. Supported camera curves include Apple Log, S-Log3, V-Log, ARRI LogC3/LogC4, Canon Log and D-Log.

- Convert through a pinned OpenColorIO config or the camera maker's official LUT.
- ARRI's official LUT applied to an AMIRA clip matches the camera's own Rec.709 output (median ΔE2000 about 0.5).
- Phone HDR (HLG/PQ) converts to SDR too.

**One look across every shot**

![A backlit shot before and after the shared grade layer](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/en/look.jpg)

Apply one grade layer to every shot in a Work. You can also:

- fit editable grade values to a reference image;
- check that skin, sky and other protected areas stay consistent between shots, and stop the render if they don't.

## 🧰 Capabilities

Under the workflows sit 52 operations that can also be called on their own. The agent combines them as needed:

| Area | Count | What it covers |
|---|---|---|
| Understanding footage | 7 | Media specs, frame grabs, picture and sound signal scans, local speech transcription, transcript import, comparison with a reference text, multicam offset |
| Picks to plan | 7 | Turns chosen talk segments, tutorial steps, camera cuts, course content, match rallies and translations into a cut plan that can run; can also preview a tutorial's result up front |
| Timeline and frame | 8 | Trims and speed, local revisions, rendering, reframing, screen zoom and highlight, overlays, motion on stills, still color normalization |
| Captions | 3 | Timing that follows the cut, styled burn-in, a check for missing text |
| Audio | 5 | Extraction, mixing, fades, macOS system voices, beat alignment checks |
| Color and texture | 9 | Color measurement, grading by sentence, reference fitting, consistency between shots, LUTs, HDR and Log conversion, film texture |
| Works and versions | 5 | Version history and restore, Work rendering, variants, batch export, which steps a change affects |
| Brief and style | 5 | Creative briefs, suggestions, reference transfer, style recipes, side-by-side previews of 2–4 looks |
| Delivery checks | 2 | Technical QC, and whether a tutorial's result was really produced |
| Generation | 1 | Keeps the ledger for your chosen generation model; an unclear submission is never sent twice automatically |

The repository also includes:

- 🎞️ **[Film recap pipeline](workflows/raven-film-recap/douyin-film-recap/README.md)**: a complete production tool you can install on its own, from subtitles and shots to storyboard, voice-over, vertical video and a QC report.
- 🎭 **Drama tools**: check that character state and storyboards stay consistent; after a change, list the scenes it affects from the dependencies you declared.
- 🧩 **Blender bridge**: import cuts into Blender, read back your manual changes, exchange grade parameters.
- 🧪 **Smart orchestration (experimental)**: turns a sentence into a task spec and a step graph, schedules it, resumes after a stop and checks every step; when the model isn't strong enough it falls back to a safer method and says so. Tested only with synthetic media and simulated models so far, and off by default. See [harness/](https://github.com/dengxianghua888-ops/reel-scribe/tree/main/harness).

See [atomic/](atomic/) for the full list and [registry/router.md](registry/router.md) for task routing. Most docs are in Chinese.

## 🔒 Safe to hand over

| You worry that | What Reel Scribe does |
|---|---|
| One change shifts something else | Sets the edit scope first; a change outside it is not committed |
| A bad edit can't be undone | Every change is a new version and the old ones stay |
| The original footage gets altered | Source files are only read; results go to a new location |
| "Done" isn't really done | Every run leaves a receipt, and the render is read back and checked |
| It quietly does something else | Unsupported parameters or unsuitable footage stop the run with a reason |
| Keys and costs | Reading the skills needs no key; whether to use an online model, and which, is up to you |

> **Where it stands**: most operations have automated tests, mainly on synthetic media; some color operations have also run on real footage. The workflows and style cards are written-up editing methods that have not yet been validated on a large number of real videos. Details in the [development status](docs/development-status.md) (in Chinese).

## 🚀 Quick start

**1. Get the library**

```bash
git clone https://github.com/dengxianghua888-ops/reel-scribe.git
cd reel-scribe
```

**2. Point your agent at the entry, then just describe the task**

Open the repo in Claude Code, Codex or another agent that can read local files:

```text
Read skills/editing-skill-library/SKILL.md first and pick the right workflow.

I have a talking-head video with subtitles and want a three-minute explainer.
List the segments you'd keep, cut or adjust, with reasons.
Keep complete arguments and natural pauses. Give me the edit plan first.
```

Reading the skills needs no API key; your agent decides which model and tools to use.

**3. When you want rendered output, turn on the local executor**

```bash
python3 scripts/install_doctor.py --root "$PWD"   # checks FFmpeg, numpy and friends
```

- The local MCP server exposes three tools by default, `list_skills`, `diagnose_installation` and `run_operation`; one tool per operation can be opened by group, see the [local setup guide](docs/local-setup.md).
- For film recaps, use the [film recap pipeline](workflows/raven-film-recap/douyin-film-recap/README.md) with storyboards, captions, rendering and QC.

## 🏗️ How it works

```mermaid
flowchart TB
    U[Your sentence + footage] --> W[Scenario workflow: how should this be cut]
    S[Style cards: how should it be told] --> W
    W --> C[Edit plan and scope: what may change, what may not]
    C --> A[Atomic operations: cut · captions · audio · frame · color]
    A --> R[Local executor, or your MCP servers, CLIs and editors]
    R --> V[Versions · receipts · render readback]
    V -->|say one more thing| W
```

| Folder | Contents |
|---|---|
| [workflows/](workflows/) | 17 editing workflows by scenario |
| [styles/](styles/) | 580 narrative, pacing, sound and visual style cards |
| [atomic/](atomic/) | 52 operations for media, captions, audio, color and timelines |
| [contracts/](contracts/) | Inputs, outputs, edit scopes and handoff protocols |
| [runtime/](runtime/) | The local executor |
| [registry/](registry/) | Skill index and task routing |

## 🤝 Contributing and license

- Share your editing needs, integration experience or problems in [Issues](https://github.com/dengxianghua888-ops/reel-scribe/issues). If it helps you, a ⭐ star is appreciated; use Watch → Releases to follow new versions.
- More docs (Chinese): [development status](docs/development-status.md) · [local setup](docs/local-setup.md) · [releases](https://github.com/dengxianghua888-ops/reel-scribe/releases) · [migration](docs/migration-v0.3.md)
- License: the film recap production subset is MIT; the general library and some reference material have their own terms. Read the [license and sources notes](LICENSES.md) before commercial use or redistribution.
- The demo footage is made from Netflix's *Sparks* (CC BY 4.0); see the [attribution and changes](provenance/distribution-notices/readme-demo-media-NOTICE.md).
