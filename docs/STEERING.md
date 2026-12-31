# Who steers the world

A world can be a campaign led by a game master, a place its players run by voting, one studio's
story, a free-for-all, or left to chance. Whoever makes the world chooses, in one table that
everyone can read.

What gets steered is trouble and luck: the [story desk](STORY_DESK.md)'s pressures, such as a hard
winter or a good harvest. Whoever is steering picks from the same published list and spends the same
public budget. Nobody, not even the studio, gets to decide how it ends. The economy and the players do that.

```bash
uv run questless run campaign_town --story scenarios/stories/the_closing_pass.toml
uv run questless run council_station
uv run questless run wild_town
```

## Choose who decides

Add `[steering]` to a world that has a `[story]` table. Use one of these, or several together.

| Table | Who decides | Settings |
|---|---|---|
| `[steering.studio]` | The people named | `who` |
| `[steering.campaign]` | A game master, with dice for what the players try | `game_masters`, `dice`, optional `outcomes` |
| `[steering.vote]` | The players, by simple or qualified majority | `voting_days`, and the settings below |
| `[steering.anyone]` | Anybody, who then waits before their next one | `wait_days` |
| `[steering.chance]` | Nobody. The world rolls every day | `a_day`, from just above 0 to 1 |

Every table also takes `first_day` and `last_day`. For votes these are the days people can propose,
so a proposal made on the last day is still voted on and can start. That lets a world change hands
on a date players knew from the start:

```toml
[steering.studio]
who = ["studio"]
last_day = 39

[steering.vote]
first_day = 40
voting_days = 3
```

A world with `[story]` and no `[steering]` works as before: whoever runs it decides.

## A campaign with dice

The game master writes chapters in a story plan. A chapter can have a **check**, for what the players
try to do about it:

```toml
name = "The Closing Pass"
by = "maren"              # one of the world's game_masters

[[press]]
day = 40
pressure = "snowed_in"
days = 6
why = "The pass closes with the last carts still on it."
check = { attempt = "The players dig a path through the drifts.", difficulty = 14, modifier = 5 }
```

The engine rolls a d20, adds the modifier and compares it with the difficulty. The result decides
how much of the trouble is left. For a gift, such as a good harvest, a good roll brings more of it.
A rumour counts as trouble.

| `dice` | How it reads the roll | What is left, unless you set `outcomes` |
|---|---|---|
| `"pass_or_fail"` | Reach the difficulty and it works, as in fifth-edition fantasy games | success 0.5, failure 1 |
| `"four_degrees"` | Ten or more above or below is critical, and a natural 20 or 1 moves the result one step, as in second-edition science-fantasy games | critical success 0.25, success 0.5, failure 0.75, critical failure 1 |

The roll, the difficulty and the result go on the public record. The same roll comes up again if a
save is reloaded. The full price must be in the budget before the roll, and a softened pressure costs less.

This is only the core d20 check. Classes, spells, monsters and character sheets belong to your game,
which works out the modifier. See [Using published game rules](#using-published-game-rules).

## A vote

Any player can propose a pressure, with a reason. Votes are taken for `voting_days`, people can change
their vote until then, and a proposal that carries starts by itself.

**One person, one vote.** `majority` is the share of votes cast. It's 0.55 unless you change it, and
it has to be above one half: 0.501 is close to "more than half". `quorum` is how many must vote for
the result to count.

**Qualified majority.** Add `members`, each with the number of people it speaks for: guilds, towns,
factions. It then takes two majorities at once, the way the
[EU Council](https://www.consilium.europa.eu/en/council-eu/voting-system/qualified-majority/) does
it:

```toml
[steering.vote]
voting_days = 3
majority = 0.55             # of the members
majority_of_people = 0.65   # that the members voting yes speak for
block_at_least = 2          # fewer than this can't block on numbers of people alone

[steering.vote.members]
ice_miners = 40
reactor_crew = 25
dockers = 15
hydroponics = 12
security = 8
```

A few big members can't outvote many small ones, and many small ones can't outvote most of the people,
unless fewer than `block_at_least` members hold out. Leave that setting out to drop the exception. Not
voting counts as a no, as an abstention does in the Council, whose own numbers are 55%, 65% and 4 members.
How a member makes up its mind is up to your game.

If the budget has run out by the time a vote is counted, nothing starts, and the proposal shows as
`passed_not_started`.

## Chance

Each day has an `a_day` chance of a pressure, picked evenly from the list, with a random length and
a strength from 0.25 to 1. If the world can't afford it that day, nothing happens. The dice come
from the world's seed, so a run can be replayed, and anyone who knows the seed can work out what is
coming. In a live world, use a long random `seed` and keep it to yourself. A short one can be
guessed from a few public events.

## Mixing them

Everyone spends the same budget. If chance or the players have used it up, a written campaign's next
chapter is refused and `--story` stops there. Leave room in the budget, or keep chance to days the
campaign doesn't use.

## In code

```python
# In campaign_town
sim.press("hard_winter", 20, "Chapter one.", by="maren",
          check={"attempt": "They dig.", "difficulty": 14, "modifier": 5})

# In council_station, from day 40
p = sim.propose("dockers", "solar_storm", 5, "A drill.")
sim.vote("ice_miners", p, True)

# In any of them
sim.steering()      # who decides, the rules, and every proposal: safe to show players
sim.story()         # what has happened, who decided it, and any roll
```

Over HTTP, use the actions `press`, `propose` and `vote`, and `GET /v1/steering`
([GAME_API.md](GAME_API.md)).

## What your game has to do

- **Know who is who.** The engine believes the name it's given. Your game must make sure nobody plays
  the studio, votes twice under two names or takes extra turns as "anyone".
- **Use made-up ids, not real names.** The names given in `by` are shown to everyone. How each person
  voted isn't shown, but it is in the save file. Members' votes are shown, because they speak for others.
- **Expect hidden things to leak where anyone can act.** Players aren't told how long a pressure will
  last or how many points are left. In a world open to anyone, a refusal still says the world can't
  afford something, and somebody patient can narrow it down from that.
- **Expect people to plan ahead.** A proposal says how long its pressure would last, so in a world
  that votes, traders know what's coming.

## What this version doesn't do

- Votes decide events. They can't change the world's rules, such as taxes, or change `[steering]` itself.
  Whoever runs the server can still change the world file, so the handover is a public promise, not a lock.
- Nobody inside the world votes. The characters have no say yet (elections are milestone M32).
- Checks are single rolls by the game master. There's no advantage, no initiative and no combat.
- The dashboard shows who was behind a quest's cause, but has no buttons for voting.

## Using published game rules

Questless includes no text, names or tables from any published game. Rolling a die, adding a number
and comparing it with a target is written here from scratch. If your game goes further:

- **Dungeons & Dragons:** Wizards of the Coast publishes System Reference Documents 5.1 and 5.2.1
  under CC-BY-4.0 ([creator FAQ](https://www.dndbeyond.com/creator-faq)). You can use what's in them if
  you credit them. The rest of the books, and the name, aren't included.
- **Starfinder second edition:** its rules are under the ORC License
  ([notice](https://2e.aonsrd.com/licenses)). The Starfinder name and logos aren't, and Paizo's
  Compatibility License doesn't cover apps
  ([FAQ](https://paizo.com/licenses/compatibility/faq)).

Read the licences yourself before you publish. This was checked on 2026-12-30 and isn't legal advice.
Questless isn't affiliated with or endorsed by either company.
