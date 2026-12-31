# Tell a story without writing the ending

A storyteller can make life harder for a world: a hard winter, a flooded mine, a solar storm. They
can't decide what happens because of it. The engine works out who goes short, what prices do and
which quests appear, and players decide the rest.

This is a first version of idea W17 in [WORLDS.md](WORLDS.md). There are two worked examples, a
fantasy town and a space station, each with a disaster and a rumour to try:

```bash
uv run questless run scenarios/storytellers_town.toml --story scenarios/stories/first_frost.toml
uv run questless run scenarios/storytellers_town.toml --story scenarios/stories/loose_talk.toml
uv run questless run scenarios/storytellers_station.toml --story scenarios/stories/long_dark.toml
uv run questless run scenarios/storytellers_station.toml --story scenarios/stories/false_alarm.toml
```

## The world says what a storyteller may do

Whoever makes the world adds a `[story]` table. It's part of the world's public rules.

```toml
[story]
budget = 20          # points on day 0
refill = 0.1         # points gained a day
most_saved = 30      # points never pile up past this
at_once = 2          # pressures that may run at the same time

[story.pressures.hard_winter]
name = "Hard winter"
effect = "site_output"
site = "farms"
factor = 0.4         # what is left of the harvest at full strength
days = [10, 30]      # shortest and longest it may last
```

`effect` is `site_output`, for what one place produces, `transport_capacity`, for how much the roads
(or shuttles, or canals) carry, or `hoarding`, for a [rumour](#spread-a-rumour). For the first two,
a `factor` above 1 is a gift, such as a good harvest. The defaults are `refill = 0`, `most_saved`
equal to the budget, and `at_once = 1`.

**One point is one place at a standstill for one day.** The engine works out the price, so nobody can
call a disaster cheap. A winter that takes 60% of the harvest for 20 days costs 0.6 × 20 = 12
points. The road counts once for every place whose goods travel on it, and stopping the place the
haulers work from counts as stopping the road too. Gifts cost points as well.

## Spread a rumour

A rumour changes nothing except what people want. Word goes round that something will run short, and
everyone who uses it tries to keep more than usual.

```toml
[story.pressures.bad_harvest_talk]
name = "Talk of a bad harvest"
effect = "hoarding"
good = "food"
factor = 5           # people try to keep five times what they usually do (more than 1, up to 10)
days = [5, 20]
```

The engine doesn't ask whether the rumour is true, and doesn't tell players. They can find out, because
the evidence behind a quest shows what was measured. If only the talk is behind a food shortage, it
says how much of what buyers asked for was only to put by, and says nothing of a failed harvest. If the harvest
failed as well, it says both.

**A rumour costs one point for each day's use of the good that people try to put by.** In the example
town people keep 3.5 days of food on average. Wanting five times that is 14 days extra, so 14 points.
It never costs more than one point for each day it runs. People want whole units, rounded down, so a
strength just under 1 can buy a little less than it costs. If two rumours about the same good run at
once, people act on the stronger one, and each is charged in full.

**A rumour from the desk may last at most 20 days.** The price counts only what people put by. They also
keep money aside for it and buy less of everything else. In a test where talk of a bad harvest ran for 40
days, that slowed the whole town and caused far more quests than the points paid for.

When the talk dies down, people sell what they no longer want. Quests ask for what people normally keep,
not for what they would like to hoard.

## The storyteller writes a plan

A plan is its own file, so one world can be played with many stories, or with none.

```toml
name = "First Frost"

[[press]]
day = 20
pressure = "hard_winter"
days = 25
strength = 0.8       # optional: from just above 0 to 1, which is full strength
why = "The harvest came in thin, and I want to see who shares."
```

`why` is required, and everyone in the world can read it. A plan that breaks the world's rules
stops with a message saying which day and which rule.

A game can do the same live, in Python:

```python
sim.story_desk()                    # the storyteller's view: points left and what things cost
sim.press("hard_winter", days=25, strength=0.8, why="I want to see who shares.")
sim.story()                         # what players may see
sim.story_effect()                  # the same run with and without the story
```

## What the engine guarantees

- **A pressure only changes how much gets made or moved, or how much people try to keep.** It moves no coin or goods, sets no price and
  posts no quest.
- **It can't be changed or withdrawn** once it has begun.
- **It never passes its published strength.** The same pressure can't run twice at once. Two
  different ones on the same place multiply (0.4 and 0.5 leave 0.2), so choose `at_once` with that in mind.
- **It's always on the record**, with its reason. Quests the engine can trace to it also say "by the
  storyteller" in their evidence. The next section explains what can't be traced.
- **There's no way around the budget during play.** In a world with a story desk, the engine's
  free-form `shock` action is refused. Shocks the creator wrote in the world file still happen, and are
  reported as the world's own.
- **Runs replay exactly.** Each use is saved with the run.
- **No spoilers.** Players see a pressure when it starts. Its length and price stay hidden until it
  ends, because either would tell a trader when to sell.

A world can say who decides: a studio, a game master with dice, its players by vote, anyone or
chance. See [Who steers the world](STEERING.md). The engine doesn't know who is calling, though. A
game server has to decide who may use `press` and who may see `story_desk()`. Keep the messages from
a refused `press` away from players too, because they say how many points are left.

## What was the story's doing?

The evidence behind a quest names a pressure only when the engine can trace the link. Gifts are
never named, because evidence explains shortages. Trouble that
arrives much later, by a long route, isn't traced. So the report also replays the same world without
the story and shows both. These are averages over seeds 1 to 10, for 120 days:

| World and story | Quests | Quests that name a pressure | Days people spent without the staple |
|---|---|---|---|
| Town, *First Frost* | 6.8, against 0.2 without it | 3.1 | 355, against 107 |
| Station, *The Long Dark* | 30.6, against 0.3 without it | 5.5 | 1,299, against 52 |

The two pressures in *First Frost* were the same in every run, but it led to anything from 3 to 14
quests. The station did far worse: a 20-day fault still left it with shortages months later.

It's one pair of runs per seed, and tiny changes move quests around, so read large differences and
not small ones. If a player acted on a quest the story caused, that action has nothing to act on
without the story, and `player_actions_lost` counts it.

### What rumours did

Each rumour ran at full strength from day 20 to 39. The same seeds and length as above:

| World and story | Quests | Quests that name the rumour | Days people spent without the staple |
|---|---|---|---|
| Town, *Loose Talk*, nothing wrong with the harvest | 2.2, against 0.2 without it | 1.9 | 79, against 107 |
| Station, *False Alarm*, no leak | 14.6, against 0.3 without it | 0 | 83, against 52 |

Three things came out of the rules that nobody wrote:

- **A false rumour can leave a town better fed.** While the talk lasted, people went without food for 16
  to 39 days between them, in a stretch where nobody would have. But it left them with fuller cellars, and
  over the whole run 8 of the 10 towns went hungry less than without it.
- **A true one is far worse.** A 13-day winter by itself cost 204 days without food. With the same talk on top it
  was 641. When food is short the market shares it equally among everyone who asks, and people with a week's
  food at home kept asking.
- **On the station the air held out, and the workshops didn't.** Nobody went without oxygen while the rumour
  ran. People spent their money on it and had less for ore and parts. The quests came after it was over,
  from day 44 on, nearly all for those and for shield cells. The engine can't trace a link that long, so
  none of them names the rumour, and only the comparison shows it.

## Finding the true stories

The best material may be something nobody planned. This lists a run's ten most dramatic true stories,
in any world, with or without a story desk:

```bash
uv run questless run scenarios/reactor_failure.toml --tales
```

```
1. The oxygen shortage, day 25 to 38
   469 days with a quest open, added up over 48 people
   · Day 15: Reactor failure. The reactor deck: output at 40% of normal.
   · Day 25: Station Security: 11 of 24 officers cannot get oxygen; deliver 27.
   · 48 people needed oxygen. 46 of them had a quest open the longest, 10 days, Isella Drake (ice miner) among them.
   · 5 quests in all: 3 ran out of time and 2 withdrawn.
   quests: C-0001, C-0002, C-0003, C-0004, C-0005
```

A tale is one stretch of trouble over one good, and ends when a week passes with no quest for it.
Goods stuck on the way get a tale of their own, because the people in it own the good rather than
lack it. Tales are ranked by the days people had a quest open for them: one person, for one day.
Every line comes from the records of the quests listed, so a writer can check it. In Python, use
`sim.tales()`.

Three phrases are careful on purpose:

- **"Withdrawn"** means nobody the quest was for was still both going without and bidding in vain.
  They may have got what they needed, or run out of money. A hauling quest is withdrawn when goods
  stop piling up, or when buyers stop missing out on them.
- **"Traces back to"** means the engine linked the quest to the latest one, within 60 days, for
  something it depends on. It's a lead worth following, not proof.
- **"No outside cause is on record"** means the engine didn't trace one, not that there was none.

## What this version doesn't do

- A stranger with a claim needs new rules.
- Everyone hears a rumour on the same day and believes it equally. Word that travels from person to person, and
  people who doubt it, are planned as [M49](ROADMAP.md).
- Tales come only from quests. Bank failures, rivalries and people's fortunes aren't in them yet.
- There's one budget per world, not one per storyteller.
- The dashboard has no story controls yet.
