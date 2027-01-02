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
fresh_copy_days = 30         # any player may take a copy when none of them has one from the last 30 days
```

The first four are required. The others show what
[`lasting_town.toml`](../scenarios/lasting_town.toml) chose. Without them, copies go to successors, anyone may
continue, the new keeper steers, the game is included and the name is kept. `fresh_copy_days` is off unless you set it, and
`lasting_town` doesn't.

**Set `fresh_copy_days`.** A server that has been switched off hands out nothing, so the right to a copy after
45 days of silence is worth little if nobody took one before. With this, every player may take one whenever none of
them has a fresh one, while the world still runs, and the promise doesn't rest on one named successor remembering. From 7 to 3650 days.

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
| Fresh copies | With `fresh_copy_days`, gives every player a copy until one of them has a fresh one. Who took one last and when is in the world's history, and everybody can read it in `/v1/promise` |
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
town that somebody steered. In an opened copy, `python play.py` starts the server, and players' old keys open their
places in every town.

`realm.act` also takes `announce_end`, `call_off_end` and `hand_over`. `realm.events()` has the news for the whole realm
with `town` set to `None`. The towns' own events don't have it.

`questless serve lasting_valleys --save our-realm.json` runs one for several players. Everything below is the same for a
realm: the promise, the seals, the keys and downloading a copy.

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
- **See whether your game can live without you.** `questless ark check` lists other computers that the game's files name, such as
  a login server. It reads text files only, so it can't see into a game that was built into a program.
- **Practise.** `questless ark drill our-world.ark` opens the copy somewhere else, runs a day, stops and opens it again.
- **Only promise what is yours to give.** `licence` covers your world and your game. If the game has bought
  art or music that others may not use, set `includes_game = false` or leave those files out of its folder.

## If you play in one

`GET /v1/promise` says all of this in words, and a game should show it before people join.

**Keep your key.** It opens your place in any copy, wherever it runs, with your coin, goods and history as they were
on that day. An ark holds only a scrambled form of it.

**Keep a copy, if the promise lets you.** This fetches one from the running world, checks it and puts it in place of your
last one. Run it every week or so:

```bash
export QUESTLESS_KEY=your-key
questless ark keep https://harbour.example --out harbour.ark
```

It also compares the two. Whoever runs the world can add to its history. If anything you already had of that history was
changed, removed or slipped in afterwards, or the new copy lacks the players' keys, the key for seals or the game, it says
so, leaves your copy alone and puts the new one beside it. If files of the game, the engine or other players' keys changed, which
is often honest, it takes the new one, says what changed and keeps the last five it replaced this way, such as `harbour.day-120.ark`. To compare
two files you already have: `questless ark check new.ark --since old.ark`.

**Write down a seal now and then.** In a shared world `/v1/promise` has a `seal` such as `120:9f2c…`. It stands
for every rule the world began with and everything everybody did up to that day, without giving any of it away. If a copy turns up
years later, it tells you whether that is the world you lived in:

```bash
questless ark check found.ark --seal 120:9f2c… --key=your-key
```

A seal that fits is strong evidence. One that doesn't can also mean that whoever ran the world lost the key it was
made with.

**If the world was linked to another**, that one kept its seals, even if nobody wrote any down. With a copy of each,
`questless ark check found.ark --witness partner.ark` compares them all. Get the two from different people, or one of them
could have changed both. See
[LINKED_WORLDS.md](LINKED_WORLDS.md#they-keep-proof-of-each-others-past).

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

## How this compares with "Stop Killing Games"

The European citizens' initiative [Stop Destroying Videogames](https://citizens-initiative.europa.eu/stop-destroying-videogames-commissions-reply-european-citizens-initiative_en)
collected 1,294,188 verified signatures. It asks that publishers leave the games they sold in a playable state, and don't
disable them from afar without giving players reasonable means to go on without the publisher. It doesn't ask for
ownership of a game or the right to earn money from it.

On 16 June 2026 the European Commission [answered](https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=OJ%3AC_202603601) that
it plans no such law for now. It plans talks on a voluntary code of conduct, and points to the consumer law that
already applies. So as of January 2027 the EU doesn't oblige anybody to do what this page describes.

| What is asked for, or discussed | In Questless |
|---|---|
| The game stays playable when the publisher leaves | An ark has the world and the engine, and the game if the promise includes it, and starts with nothing but Python |
| No switching off from afar | A copy asks no server whether it may run, and `ark check` lists other computers that the game's text files name |
| Means to go on without the publisher | Players can hold a copy before the end, their old keys work in it if the host kept them, and the promise says who may carry on |
| Notice before the end | At least `notice_days`, from 7 to 3650 |
| Saying at the start what may happen | `GET /v1/promise`, in words, and a world that promises nothing says that too |
| No claim on the publisher's rights | You choose the `licence`, and may leave the game's files or its name out |
| Worries about the safety of servers that players run | A copy is checked without running anything in it, and can be compared with an older one. Moderation is up to whoever runs it |

What's missing: a promise is a choice, so a studio can found a world without one. The engine is under the MIT
licence, which lets anybody take these parts out. And nothing here handles refunds.

## What this can't do

- **Make anybody keep a promise.** Someone who runs a server can change its code. What a promise adds is that players
  can see it, copies are already in other hands, and a rewritten history doesn't fit the seals.
- **Know whether a copy arrived, or whose friend took it.** The server records that it sent one. A studio can also play in its own
  world under another name, so look at who has the copies.
- **Prove that somebody is silent.** A copy knows the last sign of life before it was made, and an old copy looks
  silent. Take the newest one, and ask in public before you take over.
- **Stop two people from carrying the same world on.** Both can. Each records who took it over and when, and players
  choose.
- **Give legal permission by itself.** `licence` says which terms you chose. This page isn't legal advice.
- **Pay for servers, or moderate them.**
- **Run on a Python of 2060.** The engine inside is ordinary source code that uses nothing but Python's standard
  library, which is the best chance we know of.
- **Open a very large world without being asked to.** A hostile file could fill your computer's memory or keep it busy
  for days. So `check`, `drill` and `open` want `--large` past about 400,000 things done, 100,000 days or 1,000 towns,
  and for a world that would need more than about 2 GB of memory, such as 300 towns after a few years, or 8 towns after 90. An old
  world replays every day it had, which can take hours.
- **Take personal details out.** `questless ark check` points out what looks like an email address. It can't be removed
  without changing the history.
