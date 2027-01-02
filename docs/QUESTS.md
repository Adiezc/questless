# More kinds of quests

Every world posts two kinds of job: bring goods to people who can't get them, and haul goods that
are stuck. A world file can ask for more kinds in its `[quests]` table. A world without the table
stays exactly as it was.

The rules are the same for all of them. A job is posted only when something in the world has gone
wrong, the reward is locked away before anyone sees it, and
`sim.explain(job_id)` shows the records it came from.

| Kind | What goes wrong | What the player does | Needs |
|---|---|---|---|
| [Guard](#guard-the-road) | Pirates hold up goods on the way to market | Leads armed hands and keeps goods safe | A [pirate crew](INSTITUTIONS.md) |
| [Truce](#broker-a-truce) | Pirates rob the road every day | Finds a toll both sides accept | A [pirate crew](INSTITUTIONS.md) |
| [Investigate](#investigate-a-theft) | Hungry people steal food | Follows leads, then names who did it | A `[theft]` table |

## Guard the road

```toml
[quests.guard]
days = 7       # a job asks for about as many units as are held up in this many days (1 to 30)
pay = 0.6      # share of what the goods kept safe are worth (above 0, at most 1)
hands = 5      # most armed hands one player can lead, all their jobs together (1 to 50)
hold = 5       # units each keeps safe in a day (1 to 1,000)
```

Every setting has the default shown, so `guard = {}` under `[quests]` is enough. Try it with
`questless run guarded_road`, or in Python:

```python
from questless import Simulation

sim = Simulation.from_scenario("guarded_road")
sim.step(3)
job = sim.contracts("open")[0]
print(job.reason)
# The Black Lantern is holding up about 31 food a day on the way to market;
# guard it until 217 have come through safely.

sim.accept(job.id)
sim.buy("food", 10)
sim.buy("weapons", 5)
sim.guard(job.id, 5)      # lead five hands from today, until you say otherwise
sim.step(2)
job.progress              # how many units are safe so far, under "kept"
```

- **When one is posted.** When raiders have held up at least a tenth of what was made of a good over
  three days, whether or not the owners bought it back. If all the owners are in one guild, it asks and
  pays if it can. Otherwise the town pays, unless it is short of its own reserve.
- **What it costs you.** Each hand eats a day's food and carries the weapon the town's guards carry,
  all from your own goods. Weapons wear out as fast as the guards' do. Hands you can't feed or arm
  stay at home that day.
- **What they do.** The town's guards face the crew first. Then your hands keep safe up to `hold`
  units each of what the crew would have taken. They guard only the good the job is about.
- **What you earn.** You are paid for units kept safe, so a quiet road pays nothing. The job ends
  by itself when enough are safe, and `deliver` hands it in early for a part of the pay. At the
  deadline, or once nobody has touched that good for `contracts.resolve_days` days, you are paid for
  what you kept safe.
- **Doing it badly.** If you kept less than half of what the job asked for, and the crew got more
  than you saved, it costs reputation, as letting any job run out does.
- **Who can't.** Anyone who runs a crew or has a seat in one. And nobody is paid to stop a crew that
  a player founded, or two friends could rob the road and be paid to guard it. So your hands stand
  aside when such a crew comes. Two gaps are left. Players can keep a world's own crew alive with
  gifts (`support`) and then guard against it, and a friend with a seat in that crew can choose to
  rob the goods you guard.
- **In a [realm](REALMS.md),** your hands go home when you leave town.
- **With [several players](SHARED_WORLDS.md),** a job counts towards the right to hold more only if
  at least half of what it asked for was kept safe, and not if you were in another town when it ended.

### What we measured

One scripted player took every guard job in `guarded_road.toml` for 200 days, on 20 seeds
(`experiments/guarding.py`). Standard errors are in brackets.

| | Hungry days (all people) | Carried off | Ransom paid | The player gained |
|---|---|---|---|---|
| No crew | 354 (13) | 0 units | 0 coin | - |
| A crew, and nobody guards | 1,767 (308) | 574 | 20,636 | - |
| A crew, and one player guards | 446 (85) | 40 | 8,321 | 2,746 coin (152) |

One player undid most of the crew's harm in this town. The crew never broke up: it lived on what
got past the guards. The player's gain includes goods still in hand at that day's prices.

## Broker a truce

```toml
[quests.truce]
days = 14      # how long a truce lasts, if nothing breaks it (1 to 100)
coin = 250     # most that a go-between is paid (at least contracts.min_reward)
share = 0.5    # of what the truce saved the owners, up to that (above 0, at most 1)
sure = 0.6     # share of what it makes by robbing that a crew would take without a fight (above 0, at most 1)
rounds = 4     # proposals before the talks fail (1 to 10)
```

Every setting has the default shown. Try it with `questless run uneasy_truce`, or in Python:

```python
from questless import Simulation

sim = Simulation.from_scenario("uneasy_truce")
made = []                     # what the crew made each day, from its books
while not sim.contracts("open"):
    sim.step()
    made.append(sim.institutions()["crew"]["books"]["income"])
job = sim.contracts("open")[0]
sim.accept(job.id)
sim.propose_toll(job.id, round(0.8 * sum(made) / len(made)))  # {"crew": True, "owners": True}
```

- **When one is posted.** When a crew has robbed the road every day for a week, no other crew is about, and some toll
  would suit both sides. The owners' guild asks and pays if it can, or else the town, unless it is short of its own reserve.
- **What each side would accept.** The crew would take `sure` of what it made a day that week, because this coin comes
  without a fight. The owners would pay up to what the raids cost them a day: ransom, and the worth of
  what was carried off. Neither says so. But the crew's books are public, day by day, so you can work it out.
- **Talking.** You name one toll a day, and hear whether the crew and the owners would live with it. If both
  would, the truce begins the same day. After `rounds` proposals without a deal the talks fail, which costs reputation.
- **During a truce.** The crew leaves the road alone. The owners who send goods that day share the toll by the worth of
  what they send, and keep their usual reserve of coin.
- **What breaks it.** If for three days running the toll came to less than `sure` of what a day's raid would have made,
  the crew goes back to robbing. That happens when prices rise, more goods come by, the guards get weaker, or the owners
  can't pay. So a low toll saves more a day, and a higher one may last longer.
- **What you earn.** When the truce ends, you are paid `share` of what it saved the owners: what the raids used to cost them
  a day, less the toll, for each day it held and no other crew robbed the road instead. You gain reputation if it
  runs its course. In a shared world an agreed
  truce doesn't count towards the jobs you may hold.
- **What it teaches.** Each side has a point past which no deal is better than a deal. You do well by knowing
  both points before you speak, and by leaving each side a reason to keep its word.
- **Who can't.** Anyone who runs a crew or has a seat in one, and whoever joins one during the truce isn't paid.
  Nobody asks for a truce with a crew that a player founded.
  Two gaps are left: a friend with a seat in the crew can hold it back or drive it on in the week before, and where
  players may found crews, one can spoil a truce by founding a second crew to rob the freed road.

### What we measured

One scripted player took every truce job in `uneasy_truce.toml` for 200 days, on 20 seeds (`experiments/truces.py`),
and chose tolls from public records only. Standard errors are in brackets.

| | Hungry days (all people) | Carried off | Paid to the crew | Truces, and cut short | Days of truce | The player earned |
|---|---|---|---|---|---|---|
| Nobody brokers | 1,869 (310) | 627 | 20,897 coin | 0 | 0 | 0 coin |
| Guesses, from 200 coin down | 549 (22) | 67 | 15,302 | 8.4, 1.6 cut short | 105 | 1,210 (24) |
| Names 62% of what the crew made | 573 (64) | 74 | 14,301 | 11.6, 6.9 cut short | 103 | 1,760 (32) |
| Names 80% of what the crew made | 523 (38) | 51 | 14,798 | 8.9, 0.3 cut short | 123 | 1,180 (22) |

Any truce spared the town most of the harm. Driving a hard bargain paid the go-between best, but the crew broke most of
those truces. The crew still made about 70% of what it did by robbing, so paying it off never got rid of it.

## Investigate a theft

```toml
[theft]        # people who go hungry may steal food at night
chance = 0.05  # that somebody hungry with nothing to eat steals on a given night (above 0, at most 1)
take = 3       # units of food taken at once (1 to 100)
watched = 30   # days that somebody who was caught doesn't steal

[quests.investigate]
coin = 100     # paid for the right name, before the leads (at least contracts.min_reward)
fade = 0.15    # share of it that each lead followed takes off (below 0.2)
thefts = 2     # one is posted once a guild's members were robbed this often (1 to 100)
days = 7       # in this many days (1 to 30)
suspects = 3   # fewest suspects there must be (2 to 1,000)
```

Again every setting has the default shown. Try it with `questless run hungry_thieves`, or in Python:

```python
from questless import Simulation

sim = Simulation.from_scenario("hungry_thieves")
while not (jobs := [c for c in sim.contracts("open") if c.kind == "investigate"]):
    sim.step()
job = jobs[0]
sim.accept(job.id)
sim.suspects(job.id)          # who went hungry that day, and what is known of each
sim.look_into(job.id, "name")     # "G": the first letter of the thief's name
left = sim.suspects(job.id)   # only those it fits
sim.accuse(job.id, left[0]["id"])  # True if it was them
```

- **Who steals.** Somebody who went hungry that day and still has nothing to eat at night. They take from a
  person who will still have food for the next day, and eat it themselves. Everybody hears who was robbed (the
  `theft` event), and nobody who did it.
- **When a job is posted.** On the night of a theft, if people in the victim's guild were robbed at least `thefts`
  times in `days` days. The guild pays if it can, or else the town, unless it is short of its own reserve. For
  victims without a guild, the town asks. A guild has one such job open at a time.
- **The suspects.** Everybody who went hungry that day, except those being watched. You see what each lead would say
  of each of them. Comparing the lists of two cases can help too: a thief has eaten by the next day.
- **The leads.** `trade`, `hunger` (days in a row without enough to eat), `market` (days of the last seven on which
  they bought food), `tools` (good, worn out, or none) and `name` (its first letter). Each gives one true fact about
  the thief as they were that night. You can follow one a day.
- **What it teaches.** The best lead is the one that splits the suspects into the most even groups, and that changes
  from case to case. And each lead makes you surer but costs `fade` of the pay.
- **Naming somebody.** You name one person, once. The right name pays, and that person is watched and doesn't steal
  for `watched` days. The wrong name pays nothing, costs reputation as letting a job run out does, and ends the job.
- **It can always be solved.** A job is posted only if all five leads together leave one suspect.
- **Giving it back** keeps what was found out, and what that took off the pay, so a second account can't look
  into it for free. In a shared world somebody can still spoil a job for the others, by naming the wrong person or
  giving it back late. It costs them reputation and their chance to hold jobs.
- **Privacy.** In a world with `[theft]`, `sim.npc()` and `/v1/people` give `null` for a person's coin, goods, hunger
  and needs, or a full cupboard would give the thief away. The dashboard hides it too. Whoever holds the save file or a
  [copy of the world](OUTLIVING.md) can still find out, and so can a program that runs in the same Python as the world.
- **What it doesn't do.** Players' goods are never stolen. In a [quiet town](REALMS.md) nobody steals.

### What we measured

One scripted player took every investigation in `hungry_thieves.toml` for 150 days, on 20 seeds
(`experiments/investigating.py`). Standard errors are in brackets.

| | Right | Wrong | Earned | Thefts | Hungry days |
|---|---|---|---|---|---|
| Nobody investigates | 0 | 0 | 0 coin | 46 (7) | 1,027 (137) |
| Follows all five leads | 4.3 (0.6) | 0 | 108 (16) | 44 (7) | 1,041 (138) |
| Asks until one suspect is left | 8.7 (1.5) | 0 | 684 (116) | 42 (6) | 1,049 (140) |
| Names somebody after one lead | 5.8 (1.2) | 1.6 (0.3) | 489 (101) | 44 (7) | 1,040 (138) |

Asking until one suspect is left paid best. Finding thieves hardly changed how much was stolen, and hunger not at all:
the people stole because a mine disaster had left them with nothing. `sim.explain` traces most of the jobs back to it.
