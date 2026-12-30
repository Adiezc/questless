# Community worlds and pieces

Add one file here and other people can build on it. You don't need to write code, or tests: every
file in this folder is tested automatically.

| Folder | What goes in it | Copy this to start |
|---|---|---|
| [`worlds/`](worlds) | A whole world: its goods, jobs, places and people | [`last_wells.toml`](worlds/last_wells.toml), a settlement after the collapse |
| [`institutions/`](institutions) | A bank, court, school or mixture that any world can use | [`credit_union.toml`](institutions/credit_union.toml), [`trade_school.toml`](institutions/trade_school.toml) |
| [`crises/`](crises) | Something that goes wrong, or that a [storyteller](../docs/STORY_DESK.md) can make go wrong | [`raiders.toml`](crises/raiders.toml), [`failing_seam.toml`](crises/failing_seam.toml) |

Worlds are made of pieces. *The Last Wells* gets its raiders and its school from two of the files
above with one line:

```toml
[scenario]
uses = ["../crises/raiders.toml", "../institutions/trade_school.toml"]
```

## Add yours

**In your browser:** start a new
[world](https://github.com/Adiezc/questless/new/main/community/worlds?filename=my_world.toml),
[institution](https://github.com/Adiezc/questless/new/main/community/institutions?filename=my_institution.toml) or
[crisis](https://github.com/Adiezc/questless/new/main/community/crises?filename=my_crisis.toml).
GitHub makes your copy of the project, and offers to open a pull request when you save. Paste in
one of the examples and change it.

**On your computer**, you can try it before you share it. [Install Questless](../README.md#quickstart),
save your file in one of the folders here, and run:

```bash
uv run questless check community/worlds/my_world.toml
```

It runs your file on several seeds and answers in plain words:

```
The Last Wells: Works, with things worth a look
Run for 180 days on 5 seeds.

Worth a look:
  - 13% of people went without water on an average day
```

*Worth a look* is advice, and never stops a file from being added: a famine may be the point.

**Every file needs:**

- to load, and not come out as *Broken*;
- a name in lowercase letters, digits and underscores, such as `last_wells.toml`;
- a comment at the top saying what is interesting about it;
- a credit. Everything in this project is shared under MIT, which lets anyone use it if they keep
  the notice:

```toml
[credit]
by = "Your name or handle"
licence = "MIT"
about = "One line on what it is"
url = "https://example.com"                       # optional: your site or profile
name = "Raiders"                                  # pieces only; a world already has a name
fits = "../../scenarios/baseline.toml"            # pieces only: a world to try it in
```

A piece that gives a [storyteller](../docs/STORY_DESK.md) a new pressure needs a world with a
`[story]` table: use `fits = "../../scenarios/storytellers_town.toml"`.

You can have up to three pull requests with worlds or pieces open at once, one in each. A
world can bring the new pieces it uses.

Guides: [make your own world](../docs/MAKE_A_WORLD.md) ·
[build a bank, a court or a university](../docs/INSTITUTIONS.md)

## Use someone else's

List it under `uses`. Paths start from your own file.

- **Your file has the last word.** To give the credit union more money, write
  `[institutions.credit_union]` and `treasury = 2000` in your world.
- **Crises add up.** Two pieces with shocks both happen.
- **If a piece names a place you don't have, rename it.** `failing_seam.toml` hits a mine. On a
  space station it can hit the ice field instead:

  ```toml
  uses = [
      { piece = "../crises/failing_seam.toml", rename = { mine = "ice_field" } },
  ]
  ```

  Rename also lets one world have two credit unions.
- **A piece can't change what your world already has**, such as a good or a bank of the same name,
  and two pieces can't set the same value. Using a piece twice is an
  error unless you rename something in it. You get an error that names both files.

## Credit travels with the work

A world remembers everyone whose files it was built from, and so do its save files:

```
$ uv run questless credits community/worlds/last_wells.toml
Questless by Adrian Diez Cuadrado and contributors (MIT) https://github.com/Adiezc/questless
Raiders by Adrian Diez Cuadrado (MIT)
Trade School by Adrian Diez Cuadrado (MIT)
The Last Wells by Adrian Diez Cuadrado (MIT)
```

`Simulation.credits()` gives a game the same list for its credits screen. If you build on a world
with `extends`, its credits come along too.
