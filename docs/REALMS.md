# Realms: worlds of several towns

Status: towns, roads, trade, causes that cross towns, travel, several players, quiet towns and
[wilds of thousands of towns](#the-wilds) work, and so do a [founding promise](OUTLIVING.md#worlds-of-several-towns) and [a server](#over-http).

```python
from questless import Realm

realm = Realm.from_file("three_valleys")       # a built-in realm, or a path to yours
realm.step(60)
realm.prices()                                 # what each good costs in each town
realm.town("stonepit").contracts("open")       # a town has a simulation's methods
realm.town("harrow").buy("food", 5)            # you act in the town where you are
realm.travel("stonepit", {"food": 5})          # take goods and your coin to another
realm.save("our-realm.json")
```

```bash
uv run questless run three_valleys --brief     # each town, and what they sent each other
uv run questless run two_stations              # the same idea in space
uv run questless run hard_winter               # a mine caves in, and a road closes
uv run questless run long_road                 # eight towns, most of them quiet by the end
uv run questless run open_country --brief      # 5,000 towns, made as somebody gets near
```

This is for the inside of one world, where every town has the same owner. Joining worlds that belong
to different people is another matter: [LINKED_WORLDS.md](LINKED_WORLDS.md).

## 1. The realm file

```toml
[realm]
name = "Three Valleys"
seed = 42
days = 120
start = "harrow"             # where the player starts; the first town unless you say

[towns.harrow]
name = "Harrow"
world = "../baseline.toml"   # any world file, from this file's folder

[towns.harrow.change.professions]   # merged over that world, like a file that extends it
farmer = { count = 50 }

[[routes]]
between = ["harrow", "stonepit"]
days = 2                     # how long a wagon takes
carries = 60                 # most units that can set off each way in a day

[trade]                      # optional; these are the defaults
coin = 400                   # what a trading house keeps in each of its two towns
margin = 0.1                 # least gain worth a journey, as a share of what the good costs
buy_share = 0.5              # most of what people can spare that a house buys in a day
stock_days = 5               # it stops sending once this many days' use is waiting or coming; for
                             # tools and the like, once there is also one for everybody who lacks one

[travel]                     # optional; this is the default
carries = 20                 # units of goods the player can take from town to town

[players]                    # optional: several people share the realm. The same table as in a
places = 8                   # shared world (SHARED_WORLDS.md)
buy_share_each = 0.1

[quiet]                      # optional: towns with nobody near run in less detail (section 2)
after = 120                  # days without a player near before that starts
near = 1                     # a player keeps towns this many roads away in full
asleep = 240                 # optional: after this many days without a player near, a town stops

[wilds]                      # optional: thousands more towns, made on the first visit (section 2)
towns = 4_997
beside = "harrow"            # the listed town from which a road leads into them
days = [1, 3]                # the shortest and the longest road between them
carries = 60
loops = 0.4                  # how often a town has a second road towards the middle
starts = ["Ash", "Mill"]     # a town's name is a start and an end. Leave both out for the usual ones
ends = ["ford", "wick"]

[wilds.kinds.farms]          # what these towns can be: a world file and changes, as for a town
world = "../baseline.toml"
change.mobility = { enabled = true }
share = 4                    # how common this kind is beside the others

[common_fund]                # optional, and worth having (section 4)
every = 7                    # days
share = 0.25                 # how far each town moves towards an equal treasury for each person

[promise]                    # optional: what players are owed if whoever runs the realm stops. The same
by = "Harbour Games"         # table as in a world file (OUTLIVING.md)
notice_days = 90
silence_days = 45
licence = "CC-BY-4.0"
successors = ["mira"]

[[shocks]]                   # optional: something that slows or closes a road
name = "Snow on the pass"
between = ["harrow", "stonepit"]
start = 40
duration = 20
factor = 0.0                 # share of `carries` that can still set off
```

`extends = "three_valleys.toml"` under `[realm]` starts from another realm file, as `hard_winter.toml` does.
A list in the child, such as `[[routes]]` or `[[shocks]]`, replaces the parent's.

Towns can come from different world files, with different goods and laws. They trade the goods that both know
by the same id. For several players, put `[players]` in the realm
file and not in a town's world (section 2).

## 2. How trade works

Each road has one **trading house**, with coin and a yard in both towns. Every morning, after all the towns
have finished their day:

1. Wagons that are due unload. The house offers its goods to people who are short, at the day's price.
2. For each good, best gain first, the house compares what it costs here with what it sells for there after
   tax. If the gain is worth the journey, it buys from people who have more than they need, and sends it.
3. The house keeps its starting coin in each town. Coin above that tops up its other yard if that's low, and the
   rest is paid to the people who haul goods in the town where it is.

Houses pay the market tax like anyone. Goods that come or go by road count when prices move, so a town that is
fed by its neighbours isn't priced as if it were starving, and unsold goods in the yards bring a price down. Which house goes first changes daily.
While a road is closed its house sends nothing, coin included, and pays no haulers.

A house deals only between its own two towns. A good passes through a town to a third only if people in
the middle also use it.

### Travel

`realm.travel("stonepit", {"food": 5}, coin=200)` sets off along the road, and takes as long as a wagon.
Coin weighs nothing, and you take all of it unless you say how much.

- You act only in the town where you are. On the road you can't act at all.
- What you leave behind stays yours there. So do the jobs you took on, and their deadlines don't wait. A post you
  hold is looked after by a deputy.
- Each town's guilds know you separately, and its limits are its own. Where a world lets you run three guilds and
  hold one post, you can do so in each town.
- Starting a shock or a story event is a player's action too, so it needs you to be in that town.
- You can't set off on a closed road. If it closes behind you, you still arrive.

`realm.player()` says where you are, what you have with you and what you left elsewhere. For jobs
and for goods still on order, ask each town: `realm.town(id).player()`.

### Several players

```python
realm = Realm.from_file("shared_valleys")      # up to eight players
ada = realm.join("ada")
ada.town().buy("food", 5)                      # their seat in the town where they are
ada.travel("stonepit", {"food": 5})
```

Each town follows the rules of a [shared world](SHARED_WORLDS.md). What is different in a realm:

- **Starting coin is given once,** in the `start` town, where everyone joins. Every town asks a player to keep that much
  before they give anything away.
- **The right to hold jobs goes with the player.** Jobs held in every town count towards one limit, and a job
  that runs out in one town counts against them in the next. So moving is no way around the limit.
- **Buying limits are each town's own.** A road takes a day or more, so nobody can use two in one day.
- **You can only give to somebody who is in town.** Who comes and goes isn't in other players' events, but a town's
  list of players says who is there.
- A post goes back to the deputy after `idle_post_days` away, as usual. Coming into town counts as being there.
- A seat only opens towns the player has been to.
- Whoever runs the realm isn't in any town, and can act in all of them.
- A player who [signs what they do](SHARED_WORLDS.md#8-signing-what-you-do) has one key for every town and the road:
  `ada.sign_with(...)`, then `ada.act_signed(...)` for anything they do, `travel` included. `realm.act("unlock", who="ada",
  why="...")` is for a lost key.

### Over HTTP

```bash
QUESTLESS_TOKEN=pick-something-long questless serve shared_valleys --save our-realm.json --when-ready 10
```

`questless serve` runs a realm as it runs one world, with keys for the players and the same limits: it is for a home
or a private network, not the open internet. A game asks for the town the player is in without naming it, takes them
to another with `POST /v1/travel`, and draws the map from `GET /v1/realm`:
[GAME_API.md](GAME_API.md#several-towns).

While a server has a save open, don't also take it on with `questless run --save`: the server writes its own history
over it at the next change.

In Python, `realm.events()` lists what happened in every town, each event with its `town`, and
`realm.seat("ada").events()` leaves out what she may not know: other players' business, and what happened in a town
before she first got there. The past of the `start` town is open to everybody.

A server keeps a copy of a realm from day 100 on in a file beside the save, ending in `.snapshot`, and writes it again
every 30 days and when it stops. With it an old realm opens in one or two seconds, and only what came after the copy is
played again. Without it, or if it doesn't fit, the whole save is replayed: about 7 seconds for each year of three towns,
and about a second more for every town of the wilds that was seen. In Python, `realm.save(path, quick=True)` and
`Realm.load(path, quick=True)` do the same. Don't open a stranger's copy: the save alone proves itself.
Every change is written down with a
checksum of all the towns, which takes about a tenth of a second with 60 of them.

### Quiet towns

Working out what each person does takes about 7 ms a day for a town of 100. That is nothing for three
towns and too much for hundreds. With a `[quiet]` table, a town that no player has been near for `after`
days **falls quiet**. Near means in it, on the way to it, or within `near` roads of either.

A quiet town keeps everything people own in one account and repeats an average day of its last 120 days in
full. Its output still follows prices and shocks that hit its sites, crafters still need their inputs, people eat only what
there is, and trading houses go on buying and selling there. Nobody's own story goes on: open quests are withdrawn,
no new ones are posted, and no one changes trade.
Rumours and trouble on the roads inside the town change nothing there until it wakes, though a
storyteller still pays for them.

It **wakes** before the player gets there. Everyone gets back the share of each thing they had, so no unit is
gained or lost, and quests start again once people have waited long enough for something.

- A town needs 30 days in full first, also after waking. One whose mine, fields or other sites were
  hit by trouble waits until that has been over for 30 days, or it would go on as poor as it was then.
- A quest posted after waking compares with the town's last days in full, never with quiet ones.
- It stays in full while a player holds a job from it or runs a guild there, while an institution is open or
  still paying what it owes, or if its world file has institutions, claims, legitimacy or a `[steering]` table.
  Those need every person.
- Falling quiet and waking are in the town's log, so a town still replays and its quests still verify alone.
- `summary()` says `"quiet": true`. `npc()` shows empty pockets until the town wakes.
- Without `[quiet]`, every town always runs in full, as before.

How close a quiet town stays is in section 4.

### Sleeping towns

A quiet town still costs about a tenth of a town in full, and several MB of memory. With `asleep` in the `[quiet]`
table, a quiet town that nobody has been near for that many days **stops**: its day stands still and it is packed into
60 to 100 KB, more in an old realm. It costs no time at all until somebody comes.

When a player is within one road more than `near`, it lives the days it missed, by habit, and is quiet again. By the
time they get there it is awake as usual. Wagons that were on their way come in on the day they were due.

- **It doesn't trade while it sleeps.** Towns in full never lose a neighbour this way, because the towns beside
  them don't sleep. So a town that always stays in full, such as one with institutions, keeps its neighbours awake. A quiet
  town can lose one. If a shortage leads back to one that slept, `realm.explain` says so.
- Reading a sleeping town works and changes nothing, and shows it as it was when it stopped, with an older `day`.
  `summary()` has `asleep_since`, and `contracts()` unpacks every town, which takes a moment. Nobody can act on it, whoever runs the realm included: that is refused.
- The `start` town never sleeps, nor does one where goods that a player ordered are still to come.
- The common fund leaves sleeping towns out.
- The days it lived meanwhile are in its log, so it still replays and its quests still verify alone.
- What happened on those days joins the end of `realm.events()` when it catches up, with the older `day`, except that
  each day ended.
- The [seals](OUTLIVING.md) players write down cover everything done anywhere, but not the daily figures of towns
  that were asleep that day, nor of the wilds.

### The wilds

A realm file lists its towns one by one. `[wilds]` adds up to 100,000 more without listing them. The realm's seed
decides what each is called, what kind it is and where its roads lead, and a town is only made when somebody gets
**near**: within `[quiet] near` roads of a player, or of where a player is going.

```python
realm = Realm.from_file("open_country")        # 5,000 towns, 3 of them made
realm.known()                                  # the towns for a map: listed, made, or one road further
realm.unseen                                   # how many nobody has been near
realm.step(60)
realm.travel("silverridge")
```

- **A new town has a past.** If somebody gets there on day 300, it has lived 300 days on its own: in full until it
  would have fallen quiet, then by habit, and the last 30 days in full again. So it has prices, savings, hunger and
  open quests, and every one of them can be checked from the town's own log.
- **That past depends only on the seed and the day.** It is the same whichever way somebody came and whatever else
  happened in the realm, and a save with the same actions makes the same towns.
- **Nobody traded with it before.** Its roads open when the town at the other end is made too. So the first traveller
  brings trade, and a town that lacked tools or food can now buy them (section 4).
- Until then it costs nothing: it has no day, no coin in the common fund and no place in `realm.towns`.
  `realm.town(...)` says that nobody has been near.
- A player's own map, `realm.known("ada")`, shows only where she has been and one road further. Where others have been
  is their business.
- Its events are listed when it's made, with the days they happened on, except that a day ended. So a town can add older days to the end of
  `realm.events()`. Go by `seq` for what is new, and by `day` for when it was.
- With more `towns`, the same seed gives the same ones near the middle.

`[wilds]` needs a `[quiet]` table, and its kinds can't have institutions, claims, legitimacy or `[steering]`, because those
keep a town in full for good. The towns players live in can be listed, and have all of that.

### Causes that cross towns

When less of a good comes by road than usual, a quest says so, and the realm asks the towns that used to send
it. `realm.explain("anvil", "C-0004")` follows the shortage back. Part of what it says:

```text
Stonepit, Day 40: The mine: cave-in at the mine factor set to 0.10 by an external shock.
Stonepit, Day 63: Iron ore production output fell to 3.33/day (normal 37.60/day).
Stonepit, Day 63: Tools production output fell to 0.67/day (normal 9.53/day).
Day 64: Stonepit sent Anvil 0 tools a day (normal 2.17).
Day 65: Market for tools: 0/day came by road (normal 2.23/day).
```

Causes come before what they led to. The days differ because wagons take time: what arrives on day 65 set off on
day 64, bought from what Stonepit had after day 63. A road that closed, or that was slowed and full, is named too,
if the good had still been using it in the week before. `realm.causes(...)` gives the same as
data. `town.explain` and the quest's own record stop at the town's edge, so a town can still be checked alone.
What the realm adds isn't stored: it's worked out from the towns' records and the list of wagons, and gives the
same answer on any later day. It shows what fell together and in what order. It doesn't prove that the quest wouldn't
exist otherwise, because a realm can't replay "what if" yet.

## 3. What stays true

- **Nothing appears or vanishes.** Each town's ledger records what left and what arrived. After every
  day the realm checks that whatever left one town reached another or is on the road.
- **It replays exactly.** A save holds the rules and what the player did. Loading plays it again and
  compares the result.
- **Towns don't disturb each other's dice.** Each town's seed comes from the realm's seed and the town's id.
  Adding a town changes the others only through trade and the common fund.
- **Every quest can still be checked.** Wagons are entries in each town's own log, so
  `realm.town("anvil").verify("C-0001")` replays that town alone.
- **Players can't forge a wagon.** Only the realm can take those actions.

Replays that ask "what if this hadn't happened?" are refused for a town in a realm. They would keep the
neighbours' trade as it was, and it would have been different.

## 4. What the tests show

[`experiments/towns.py`](../experiments/towns.py) runs the two calm realms for two years on 10 seeds: with the
towns cut off, with roads, and with roads and a common fund. These are medians, and
[the full results](../experiments/results/towns.md) have every town.

| | Cut off | Roads | Roads and fund |
|---|---|---|---|
| Stonepit (mines): hungry days, first 120 days | 1,302.5 | 122 | 142 |
| Stonepit: hungry days, last 120 days | 1,892.5 | 165.5 | 227 |
| Anvil (smiths): hungry days, first 120 days | 75 | **267.5** | **254** |
| Anvil: hungry days, last 120 days | 2.5 | **303.5** | 1 |
| Anvil: coin left after two years | 100% | 45% | 72% |
| Meridian (short of air): hungry days, first 120 days | 2,601.5 | 1,327 | 1,327 |
| Meridian: hungry days, last 120 days | 4,177 | 3,584 | 1,204.5 |
| Meridian: coin left after two years | 100% | 18% | 79% |

- **Trade feeds towns that can't feed themselves.** Early on, hunger falls by about 90% in Stonepit and by
  half in Meridian.
- **Roads alone can ruin a town in the long run.** A town that buys more than it sells runs out of coin. Then it
  can't pay its guards, and people can't buy the food that arrives. After two years Anvil was hungrier than with
  no road at all, and guards in Anvil and Meridian had missed over 60,000 coin in wages.
- **Sharing taxes fixes most of that.** With a common fund the median run paid every wage, but not every run
  did: in the worst, Anvil ended with 39% of its coin. The poorer towns still end with less than they began with.
- **Trade can hurt a town at first.** Anvil could nearly feed itself, and with roads it had more than three times the
  hungry days in its first 120 days. We haven't traced why.
- **Quests move rather than disappear.** Adding up the towns' medians, there are about as many with roads and a fund as
  without, but in other places. Stonepit went from 93.5 to 9.5 in two years, and Cryos, which had 7, to 164.5.
- **It isn't a cure.** Miners in a town with more ore than buyers stay poor, as they do in a town on its
  own ([RESULTS.md](RESULTS.md)).

These are two example realms, tuned so that no town is comfortable alone, and not a general law.

### Quiet towns against towns in full

[`experiments/quiet_towns.py`](../experiments/quiet_towns.py) runs three realms from the same 8 seeds, in full and with the
other towns quiet from day 120, for 480 days. Figures: [quiet_towns.md](../experiments/results/quiet_towns.md).

- **Time:** a ring of 300 towns takes 2.07 s a day in full and 0.23 s with 297 of them quiet.
- **Close:** what people eat is within 7%, the price of the staple within 8%, and what the town makes of it
  within 12%. Hungry people a day differ by one or two in a hundred.
- **Not close:** what crosses the roads, which for a single good can stop or be many times more, how much ore, tools
  and weapons a town makes (up to about double, and more for the rarest), and the prices of tools and weapons, which drift
  by up to 60%. A town's coin ends up to 28% away.
- **Why:** a quiet town stays as it was, while one in full goes on changing trades and settling
  down. The earlier it falls quiet, the bigger the gap: after 60 days instead of 120, tools in the
  two valley realms cost about half what they should. So `after` is 120 unless you say otherwise.
- **After waking:** expect more quests for a while. In Three Valleys, two towns that had been quiet for about 80
  days posted 90 between them in the next 60 days over 8 seeds, against 28 in the same towns never quiet. Two
  seeds made up two thirds of the 90. The likely reason is that a quiet town makes too many tools and then drops back. Trouble not
  long before it goes quiet makes this worse: after a flooded mine, Stonepit posted 103 against 20 over 6
  seeds in a one-off test, and none of them named the flood.

Use quiet towns for the background of a big world, and don't draw conclusions about tools or trade from one.

### Towns of the wilds

[`experiments/wilds.py`](../experiments/wilds.py) measures what they cost and how a town made late differs from one that was
there all along. Figures: [wilds.md](../experiments/results/wilds.md).

- **A country of 10,000 towns opens in under half a second,** and its save starts at 27 KB. With 100,000 it's about three
  seconds. A day takes as long as the towns that have been made need, whatever lies beyond.
- **Getting to a new place takes a moment.** The towns around it are made on the day a traveller sets off. From day 0 that
  takes under half a second, and in an old realm up to about six. `realm.work_ahead()` lives part of their past
  beforehand, which cuts it to about one second and changes nothing else. `questless serve` calls it while nobody needs the
  realm, so the pause stays long only for somebody who moves on at once. Each town got ready takes
  6 to 15 MB of memory until somebody arrives or the players go elsewhere.
- **A town nobody traded with is a little hungrier and has far more to do.** After 240 days, a mining town made late had
  about 9 quests open, against fewer than 1 in one that had always had neighbours. Farming towns paid two thirds more for
  tools, and mining towns a quarter more for food.
- **Opening a save without its copy takes as long as making its towns did,** about a second each. With the copy, a realm
  with 16 towns seen, 10 of them asleep, opened in 1 second instead of 11.

### Sleeping towns

- **Time and room:** with 203 towns seen and the player staying home, a day took 150 ms with the others quiet and 31 ms with
  195 of them asleep. Those 195 took 11 MB together. Python keeps the memory it had for them and uses it for later towns.
- **Close:** after 330 days asleep, hunger was the same as in towns that had stayed quiet, and food cost within 6%.
- **Not close:** farming towns, which buy their ore and weapons elsewhere, paid nearly twice as much for them, because no
  wagon had come. Ore in mining towns cost 38% less, because none had left.

## 5. Making towns that need each other

1. Give each town plenty of one thing and too little of another. Keep the realm's **totals** close to
   a balanced town's times the number of towns.
2. Turn on `[mobility]`, so that people left without work by cheap imports can change trade.
3. Add `[common_fund]`.
4. Give roads room: a town of 100 that grows half its food needs about 50 units a day.
5. Run it for two years, not 120 days. Money problems take longer than that to show.

## 6. What's next

1. `questless check` (`ark check` works), `web`, `export`, the dashboard and `--tales` only know single worlds.
