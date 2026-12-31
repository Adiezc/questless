# Make your own world

A world is one TOML file. You choose its goods, jobs, places and recipes, and the engine works out
prices, shortages and quests from them. You don't need to write any Python.

The quickest start is `questless new my-world`, which gives you a complete world file to change and a
small game to try it with. `--template station` starts from the space station instead.

The worked example is [`scenarios/station.toml`](../scenarios/station.toml), a space station that
makes its own air. The fantasy town is [`scenarios/baseline.toml`](../scenarios/baseline.toml). Copy
whichever is closer to what you want.

```bash
uv run questless run scenarios/station.toml --days 60
uv run questless run scenarios/reactor_failure.toml --days 40     # the same station, in trouble
```

## The parts you name

| In the file | What it is |
|---|---|
| `[goods.<name>]` | Something people make, trade or use. It needs a base price and how far the price may move. |
| `[sites.<name>]` | A place people work away from the market. Every world already has a market. |
| `[professions.<name>]` | A job: how many people do it, where, what they start with and what they make. |
| `[guilds.<name>]` | A group of professions that pools money and posts quests for its members. |
| `[institutions.<name>]` | A bank, court, university or mixture, built from a charter: see [INSTITUTIONS.md](INSTITUTIONS.md). |
| `[quests]` | More kinds of job, such as guarding the road or brokering a truce: see [QUESTS.md](QUESTS.md). |
| `[theft]` | Hungry people may steal food at night: see [QUESTS.md](QUESTS.md#investigate-a-theft). |
| `[story]` | What a storyteller may do to this world, and how much of it: see [STORY_DESK.md](STORY_DESK.md). |
| `[steering]` | Who decides which of those happen: a studio, a game master, a vote, anyone or chance. It can also let players vote on taxes and laws. See [STEERING.md](STEERING.md). |
| `[players]` | Opens the world to several people, each with their own coin and jobs: see [SHARED_WORLDS.md](SHARED_WORLDS.md). |
| `[promise]` | What players are owed if you stop running it: notice, copies, and who may carry it on. See [OUTLIVING.md](OUTLIVING.md). |
| `[[shocks]]` | Something going wrong (or right) at a site, or on the roads between them, or a rumour that makes people hoard a good. |

Names use lowercase letters, digits and underscores, and start with a letter. A name used but never
declared is an error that lists the valid ones, so typos don't slip through.

Other characters, such as `:`, are not allowed on purpose. Two worlds can both have a good called
`ore`, and keeping the separator free means a future link between worlds can write
`meridian:ore` without either world changing its own names.

## What a job does

- **Gather:** `output = { ice = 4.0 }` makes that many units a day at the job's site.
- **Craft:** `crafts_per_day = 12` with `recipes = { oxygen = { ice = 1 } }` turns inputs into goods.
  Each craft makes one unit.
- **Haul:** `role = "hauler"` moves goods from the sites to the market for a fee. You need at least
  one hauling job if anything is gathered away from the market.
- **Guard:** `role = "guard"` is paid `town.guard_wage` a day from public money.

Any job can have `equipment`, a good that wears out and has to be replaced. Crafters always trade at
the market, so their site only decides which shocks reach them.

## What everyone needs

`needs.staple` is the good everyone uses daily: food, oxygen, water or power. People who go without
it work more slowly. Quests call that going "hungry" unless `[labels]` gives your own
word, and the exported statistics always call it hunger. If you leave it out, the staple is `food`. There is one staple per world for now.

## What things are called

`[labels]` changes the words the engine uses in quests. It never changes what happens.

```toml
[labels]
town = "station"               # "The station will pay 233 coin..."
watch = "Station Security"     # who orders supplies for the guards
guards = "officers"            # "11 of 24 officers cannot get oxygen"
road = "the shuttle lane"      # what a transport shock hits
hungry = "without oxygen"      # "40% of ice miners went without oxygen"
```

A few words are still fixed: money is "coin", imports are "caravans" and the market is "market".

## Joining towns together

Several worlds of yours can be the towns of one realm, with roads and trade between them:
[REALMS.md](REALMS.md).

## Building from pieces

A world can use institutions and crises that other people have written, and keeps their credit:

```toml
[scenario]
uses = ["../institutions/credit_union.toml", "../crises/raiders.toml"]
```

Paths start from the file they are written in. These are right for a world saved in
`community/worlds/`.

[community/README.md](../community/README.md) explains how to use, rename and adjust them.

## Getting the balance right

Most new worlds fail quietly at first: people run out of money or the staple within a few weeks.
`uv run questless check community/worlds/my_world.toml`
runs several seeds and points out the usual signs. These habits prevent most of them.

1. **Make slightly more staple than people use.** 100 people using 1 a day need about 105 to 110 of
   capacity, because equipment breaks and skill varies.
2. **Let every job roughly break even.** Daily income should cover the staple and the equipment it
   wears out. Gatherers also lose `transport.fee_rate` of their sales to haulage.
3. **Give crafters spare capacity.** The station first had 6 engineers, just enough on paper. On 4 of
   10 seeds parts ended the year at more than 2.5 times their normal price. With 8 engineers and 2
   fewer prospectors, none passed 2 times.
4. **Check haulage.** Haulers × `capacity_per_merchant` should be comfortably above site output.
5. **Run several seeds for a year.** One seed can look fine by luck. Use
   `questless export scenarios/my_world.toml --seeds 10 --out data/` and look at hunger and prices.

Then add a shock in a second file that `extends` the first, as
[`reactor_failure.toml`](../scenarios/reactor_failure.toml) does, and read the quests it causes.

## Sharing a world

World files are a good first contribution, and need no tests: add yours to
[community/worlds/](../community/README.md).
