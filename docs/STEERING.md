# Who steers the world

A world can be a campaign led by a game master, a place its players run by voting, one studio's
story, a free-for-all, or left to chance. Whoever makes the world chooses, in one table that
everyone can read.

What gets steered is trouble and luck: the [story desk](STORY_DESK.md)'s pressures, such as a hard
winter or a good harvest. Whoever is steering picks from the same published list and spends the same
public budget. Nobody, not even the studio, gets to decide how it ends. The economy and the players do that.

A world can also let its players vote on its [taxes and laws](#votes-on-taxes-and-laws).

```bash
uv run questless run campaign_town --story scenarios/stories/the_closing_pass.toml
uv run questless run council_station
uv run questless run wild_town
uv run questless run voting_town
uv run questless run proving_town
```

## Choose who decides

Add `[steering]` to a world that has a `[story]` table (a world that only votes on rules doesn't need one).
Use one of these, or several together.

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
save is reloaded. The full price must be in the budget before the roll, and a softened pressure usually costs less.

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

## Votes on taxes and laws

Players can change a world's rules by vote, if the world allows it. Whoever makes the world lists the
rules, with the lowest and highest each can go. Any rule not on the list can't be voted on, and a world
without the list has no votes on rules at all.

```toml
[steering.vote]
voting_days = 3
pressures = false           # vote on rules only; leave it out to vote on events as well

[steering.vote.rules]
"town.market_tax" = [0.0, 0.2]
"town.guard_wage" = [4, 12]
```

| Rule | What it is |
|---|---|
| `town.market_tax` | Share of every sale that goes to the town |
| `town.upkeep_rate` | Daily levy on the coin someone holds above the free amount |
| `town.upkeep_exempt` | That free amount |
| `town.guard_wage` | What the town pays each guard a day |
| `chartering.players_may_found`, `chartering.players_may_work` | Whether players can start institutions and [guilds](GUILDS.md), or take a post such as judge |
| `chartering.max_per_player`, `chartering.min_treasury` | How many institutions and guilds one player can run, and the least coin to start one |
| `chartering.max_dues` | Highest dues a player's guild can charge |
| `chartering.min_wage` | Least daily wage at a new institution |
| `chartering.max_loan_fee`, `chartering.max_court_fee`, `chartering.min_protected` | Highest loan fee at a new bank, highest fee at a new court, and the least coin a new court leaves a borrower |
| `chartering.untaxed` | How much of its own coin an institution or a player's guild holds before it pays the levy |

The majority is counted the same way as for any other vote. A change that carries holds from when the
day voting closes runs, and stays until another vote changes it. Trades a player makes before that
day runs still go by the old rule. If two votes on one rule close on
the same day, the later proposal stands. Institutions that are already open keep the terms they were
founded with, and only new ones follow a new law on wages, fees or what courts protect. A player's guild
keeps its dues until its founder next changes them.

Mixing works here too. With a `[steering.studio]` table and `pressures = false`, the studio tells the
story and the players make the laws.

### Rights no vote can remove

A majority could otherwise take everything from a minority. So every world with votes on rules starts
with these four rights:

| Right | What no vote can do |
|---|---|
| `keep_property` | Raise the daily levy above 5%, counting the top-up (`reserve_rate`) a town adds while it's short of coin, or the tax on sales above 25% |
| `enough_to_live` | Lower the coin that is free of the levy, or that a new court must leave a borrower, below where it started |
| `fair_pay` | Cut the guards' wage, or the least wage at new institutions, below half of where it started |
| `take_part` | Stop players starting institutions and guilds or taking posts, or set the number they can run to zero, if the world began by allowing it. Nor ask for more coin to start one than a new player begins with, set the least wage there above what guards began with, or make new courts leave a borrower more coin than a new player begins with |

If the world itself starts past one of these limits, its starting figure is the limit instead. Higher tax
bands count too: with a top band of 8% and a top-up of 2%, players are told the levy can reach 10%.

To protect fewer, list the ones to keep: `rights = ["keep_property", "fair_pay"]` under
`[steering.vote]`, or `rights = []` for none. If your limits would break a right, the world won't load,
and the message says which one. Players can read the list in `sim.steering()["rights"]`.

These rights only limit votes. They don't promise anyone a living: a levy of 5% a day still halves the
coin someone holds above the free amount in two weeks, if they earn nothing. If people vote every tax
down to nothing, the town can run out of coin to pay its guards.

## Laws that say what they're for

A proposal to change a rule can say what it should achieve and for how long. If it carries, the rule
changes for that many days and then goes back by itself. The world publishes the figures from before and
during, so people can look at them and vote again.

```python
sim.propose_rule(
    "ana", "town.guard_wage", 12, "Better paid guards will keep the road open.",
    aim={"measure": "hungry", "at_most": 0.05}, days=30,
)
```

A law can run for at most 3,650 days. An aim is one of these, with `at_most` or `at_least`. All are shares from 0 to 1, except the price.

| `measure` | What is averaged over the days the law holds |
|---|---|
| `hungry` | People who go without the world's staple, such as food, or oxygen on a station |
| `idle` | People with no work |
| `unpaid_wages` | Guards' wages the town couldn't pay |
| `richest_tenth` | Coin held by the richest tenth |
| `price` | The price of a `good`, in coin |
| `shortage` | Demand for a `good` from people who could pay, left unmet |

A world can insist on it. With `laws_end_within = 90` under `[steering.vote]`, every law needs an aim and
ends within 90 days. The one exception is a vote to drop a law early and put the lasting rule back.

- **To renew a law,** propose it again while it holds, early enough for the vote to be counted before it
  ends. A later vote on the same rule replaces the law that holds, and the replaced one doesn't come back.
- **When it ends,** the rule goes back to the last change that was voted in for good, or to how the
  world began.
- **To see how it's doing,** read `sim.steering()["laws"]`: the average over as many days before as the law is meant to
  last (fewer if the world is younger), the average so far, and whether the aim was `reached`.

### Was it the law?

Reaching the aim doesn't mean the law did it. Here is what happens in `proving_town`, where bandits cut
the road from day 15 to day 34. On day 37 people propose the law above, and it holds from day 40 to 69:

| | Before | While it held |
|---|---|---|
| People who are hungry | 25.57% | 0% |

The aim was reached. But the bandits had already gone, and `sim.law_effect("P-0001")` says so:

> People who are hungry, on average over 30 days: 0% with the law, 0% without it. The law made no difference
> to this figure.

It replays the run with the law and without it, four times each, with tiny changes to what the town
makes. If the law's runs all beat the others, or all fall short of them, it says that. If the two groups
overlap, it says nobody can tell. A law proposed on day 17 to raise the tax on sales to 20% for 60 days gives
13.12% to 14.27% with it and 12.2% to 13.07% without: every run did worse with the law.

Four runs each is a small sample, and they all share the same town and the same trouble. If a replay couldn't repeat
everything players did, it says the result is a guess. So the answer is about this run, not about whether such a law is a good idea in general.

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

# In voting_town
p = sim.propose_rule("ana", "town.market_tax", 0.1, "The guards need paying.")
sim.vote("ben", p, True)

# In any of them
sim.steering()      # who decides, every proposal, each rule players can change, and the rights
sim.story()         # what has happened, who decided it, and any roll
```

Over HTTP, use the actions `press`, `propose`, `propose_rule` and `vote`, and `GET /v1/steering`
([GAME_API.md](GAME_API.md)).

## What your game has to do

- **Know who is who.** The engine believes the name it's given. Your game must make sure nobody plays
  the studio, votes twice under two names or takes extra turns as "anyone".
  In a [shared world](SHARED_WORLDS.md) the engine fills in who is acting, so there it's enough that one
  person has one id.
- **Use made-up ids, not real names.** The names given in `by` are shown to everyone. How each person
  voted isn't shown, but it is in the save file. Members' votes are shown, because they speak for others.
- **Expect hidden things to leak where anyone can act.** Players aren't told how long a pressure will
  last or how many points are left. In a world open to anyone, a refusal still says the world can't
  afford something, and somebody patient can narrow it down from that.
- **Expect people to plan ahead.** A proposal says how long its pressure would last, so in a world
  that votes, traders know what's coming.

## What this version doesn't do

- Votes can't change `[steering]` itself: who votes, how votes are counted, or which rights are protected.
  Whoever runs the server can still change the world file, so the handover is a public promise, not a lock.
  A [founding promise](OUTLIVING.md) goes further: when somebody else takes a world over, the studio's power ends.
- `law_effect` leaves out one law at a time. What players did is repeated as it was, although without the
  law they might have acted differently.
- The higher tax bands of a world with several (`levy_brackets`), the dues of the world's own guilds and the terms of
  institutions already open can't be voted on.
- A quest's causes name what went wrong, never a law. If a tax the players chose helped bring a quest
  about, its reasons won't say so.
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
