# Worlds that outlive their studio

When an online game is switched off, what people built there usually goes with it. A Questless world can be
founded with a promise about that day, and with everything players need to keep it running afterwards.

```bash
questless promise lasting_town                      # what its players are owed, in plain words
questless ark make our-world.json --out our-world.ark
python our-world.ark drill                          # starts again, with nothing but Python
```

There are two parts. The **promise** says what will happen and who may do what. The **ark** is the whole world in
one file: its rules, everything that ever happened in it, its game, and the engine it runs on. A year of a
town of 300 people with four players fits in under half a megabyte, without the game.

## The promise

```toml
[promise]
by = "Harbour Games"
notice_days = 90             # real days between announcing the end and the end
silence_days = 45            # real days without a sign of life before you count as gone
licence = "CC-BY-4.0"        # the terms on which others may carry the world and its game on
copies = "successors"        # who may take a copy while all is well: "successors" or "players"
successors = ["mira"]        # who is asked first
anyone_may_continue = true   # false: only the successors
power_passes_to = "players"  # who steers after a handover: "players" by vote, or the "keeper"
includes_game = true         # a copy has the game's own files too
keeps_name = true            # it may carry on under its own name
```

The first four are required. The others show what
[`lasting_town.toml`](../scenarios/lasting_town.toml) chose. Without them, copies go to successors, anyone may
continue, the new keeper steers, the game is included and the name is kept.

A promise that protects nobody is refused. Notice and silence are at least 7 days, somebody must be able to
continue, and somebody must be able to have a copy before you vanish, so a world with no successors has to let
its players take one.

**It is fixed on the first day,** like every rule in a save. No vote can touch it, and it binds whoever carries
the world on. Changing it means a new world.

**What the engine holds you to:**

| The promise | What the engine does |
|---|---|
| Notice | Refuses an end sooner than `notice_days` from today, or from the latest date on record if the clock was set back. The date can be put off. After calling it off, a new end needs full notice again |
| Copies | The server gives a copy to those the promise names, and to **every player** from the moment an end is announced or you have been silent for `silence_days`. While your last sign of life has a date still to come, silence can't be counted: `serve` warns you, and checking in again with the right date fixes it |
| Its history | Refuses to restart the world from day 0 once somebody has joined |
| Handover | Lets somebody take over only once the last day has passed, you have gone silent or you agree, and only if the promise allows them |
| Power | When they do, the studio and any game master lose their say over [what happens to the world](STEERING.md). The players vote from that day, or the new keeper takes their place |

## Worlds of several towns

A [realm](REALMS.md) makes one promise for all its towns. The same `[promise]` table goes in the realm file, and a
town can't make its own. If players are to steer after a handover, every town must say how they vote.
[`lasting_valleys.toml`](../scenarios/realms/lasting_valleys.toml) is an example.

```python
from questless import Realm, ark

realm = Realm.from_file("lasting_valleys")
realm.act("check_in", today="2032-01-01")      # a sign of life, with the real date. Needed before anybody joins
realm.promise()["text"]                        # what players were promised, in words, to show them
realm.join("ada")
realm.may_copy("ada")                          # whether the promise lets her take a copy today
realm.save("our-realm.json")
ark.make("our-realm.json", "our-realm.ark")    # every town, the roads and everyone on them, in one file
```

`questless ark check`, `drill` and `open` work on it as they do for one world. Whoever takes over steers every
town that somebody steered. In an opened copy, `python play.py` takes the realm on by a day and
saves it, or by more with `--days 30`.

`realm.act` also takes `announce_end`, `call_off_end` and `hand_over`. The realm's news is in `realm.promise()["news"]`
and not in the towns' events, so a game must show an announced end itself.

There is no server for realms yet. A game that runs one decides who may download a copy (ask `may_copy`), and
keeps its own way of telling players apart, which an ark doesn't hold. Realms have no seals either, so nothing shows
yet whether a copy's history was made up whole.

## If you run a world

Put `[promise]` in the world file before anybody joins, and run it with `questless serve --save`. Then:

```bash
W=http://localhost:8777/v1 J='Content-Type: application/json' H="Authorization: Bearer $QUESTLESS_TOKEN"

curl -X POST -H "$J" -H "$H" -d '{}' $W/promise/check-in          # a sign of life
curl -X POST -H "$J" -H "$H" -d '{"last": "2032-05-01", "why": "We can no longer pay for it."}' $W/promise/end
curl -X POST -H "$J" -H "$H" -d '{}' $W/promise/stay              # it isn't closing after all
curl -X POST -H "$J" -H "$H" -d '{"keeper": "mira", "why": "Mira has helped to run it for a year."}' $W/promise/hand-over
curl -H "$H" -o our-world.ark $W/ark                              # a whole copy
```

- **Check in by hand.** Starting a new world counts, and so do the other three requests here. Nothing else does. A timer that checks in for you would
  keep saying you're there after you have gone. The dates come from the server's clock, in UTC. Keep it right: once a
  date in the far future is on record, notice counts from there.
- **Give successors a copy now and then.** If they play, they can take one themselves. Give them their
  id with `"with_role": true`, because it lets them read everything.
- **Back up the file ending in `.keys`** together with the save, and move both. It holds the scrambled keys of your
  players and the key for their seals. Without it their keys stop working, and true seals no longer fit.
- **Keep arks private until they're due.** They hold what is in that file too. The server never shows a file ending in `.ark`.
- **Practise.** `questless ark drill our-world.ark` opens the copy somewhere else, runs a day, stops and opens it again.
- **Only promise what is yours to give.** `licence` covers your world and your game. If the game has bought
  art or music that others may not use, set `includes_game = false` or leave those files out of its folder.

## If you play in one

`GET /v1/promise` says all of this in words, and a game should show it before people join.

**Keep your key.** It opens your place in any copy, wherever it runs, with your coin, goods and history as they were
on that day. An ark holds only a scrambled form of it.

**Write down a seal now and then.** In a shared world `/v1/promise` has a `seal` such as `120:9f2c…`. It stands
for every rule the world began with and everything everybody did up to that day, without giving any of it away. If a copy turns up
years later, it tells you whether that is the world you lived in:

```bash
questless ark check found.ark --seal 120:9f2c… --key=your-key
```

A seal that fits is strong evidence. One that doesn't can also mean that whoever ran the world lost the key it was
made with.

**What is in a copy.** Everything everybody did, private trades and votes included, under the ids they play by.
There is no way to replay a world without that. So a world with a promise tells people before they join,
and you should play under an id that isn't your name.

## If you carry one on

```bash
questless ark check our-world.ark                                 # runs nothing that is in the file
questless ark open our-world.ark my-copy --keeper mira --why "The studio closed in May."
python my-copy/play.py
```

`open` refuses until the promise allows it, as far as that copy knows. The world then records that you keep it,
since when, and which state you started from. If a wrong clock left a sign of life with a date still to come, nothing
is granted until that is sorted out: check your own clock, and if it's right, add `--trust-clock`. `--practice` opens
a copy without taking the world over.

The ark has its own engine, so it still opens when Questless has moved on, or is gone: `python our-world.ark open …`
needs only Python 3.11 or newer. That runs code from whoever made the file, as `play.py` does, so do it
only if you trust them. `questless ark check` with your own engine runs nothing from the file, and says whether
the engine inside is the same as yours.

Give every player a new key when you can (`POST /v1/players/ada/key`). Their old one works in every copy, so
whoever runs one could use it in another.

## What this can't do

- **Make anybody keep a promise.** Someone who runs a server can change its code. What a promise adds is that players
  can see it, copies are already in other hands, and a rewritten history doesn't fit the seals.
- **Prove that somebody is silent.** A copy knows the last sign of life before it was made, and an old copy looks
  silent. Take the newest one, and ask in public before you take over.
- **Stop two people from carrying the same world on.** Both can. Each records who took it over and when, and players
  choose.
- **Give legal permission by itself.** `licence` says which terms you chose. This page isn't legal advice.
- **Pay for servers, or moderate them.**
- **Run on a Python of 2060.** The engine inside is ordinary source code that uses nothing but Python's standard
  library, which is the best chance we know of.
- **Open a very large world without being asked to.** A hostile file could fill your computer's memory or keep it busy
  for days. So `check`, `drill` and `open` want `--large` past about 400,000 things done, 100,000 days, 100,000 people
  or 1,000 towns, and for a world that would need more than about 2 GB of memory, such as 300 towns after a few
  years. An old world replays every day it had, which can take hours.
- **Serve a realm.** A [realm](#worlds-of-several-towns) can make a promise and an ark. Questless has no server for one
  yet, so handing out copies, keys and seals is up to the game that runs it.
- **Take personal details out.** `questless ark check` points out what looks like an email address. It can't be removed
  without changing the history.
